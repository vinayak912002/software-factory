# Software Factory — User Manual

This manual is for the **owner**: the person who prepares the inputs, starts the factory, answers its questions, and approves its plans. It covers what the factory does, how to set it up, how to prepare a pack and a Jira plan, how to run it, and how to respond when it stops and asks for you.

> **State of the factory (2026-11-19).** Epics E0 to E2 are done. E3 is done except one subtask: the smoke pack has not yet been built with real agents end to end. E4 (staging, hidden-scenario verifier, evidence pack, go or no-go, production, retro) and E5 (`factory fault-suite`, `factory status`, scorecard, dashboards) are not built. Sections marked **(planned)** describe behavior from the brief that does not exist yet. See `docs/build-progress.md` for the latest state.

---

## Contents

1. [What the factory does](#1-what-the-factory-does)
2. [Your role as owner](#2-your-role-as-owner)
3. [One-time setup](#3-one-time-setup)
4. [Configuration: `factory.yaml` and `.env`](#4-configuration-factoryyaml-and-env)
5. [Preparing the inputs](#5-preparing-the-inputs)
6. [Checking readiness: `factory check`](#6-checking-readiness-factory-check)
7. [Running a build](#7-running-a-build)
8. [What happens during a run](#8-what-happens-during-a-run)
9. [When the factory needs you](#9-when-the-factory-needs-you)
10. [Watching a run](#10-watching-a-run)
11. [Where everything goes](#11-where-everything-goes)
12. [Limits, budgets, and cost](#12-limits-budgets-and-cost)
13. [Safety rules the factory enforces](#13-safety-rules-the-factory-enforces)
14. [Troubleshooting](#14-troubleshooting)
15. [Command reference](#15-command-reference)
16. [Glossary](#16-glossary)

---

## 1. What the factory does

The factory builds an application from two inputs:

- **A pack**: approved Markdown documents describing the app: business rules (`BR-xx`), acceptance criteria (`AC-xxx`), technical design, test plan, release plan, and autonomy policy. The pack is reference knowledge.
- **A Jira plan**: the app's epics, stories, and tasks. Each task cites its AC and BR IDs. The tickets are the work.

For each story it writes tests, gets them reviewed and locks them. Then it builds each task through four fresh agent sessions (research, plan, critique, implement), runs the locked tests, reviews the whole story as a pull request, and merges it. Every decision about *what happens next* is made in code, never by a model. Agents only report results.

People step in only when the factory **escalates** (it is stuck and needs a decision), when a **high-risk plan** needs approval, and at the production **go or no-go**.

### The cycle

| Stage | What happens | Gate to continue | Built? |
|---|---|---|---|
| 0. Trigger | Run ID and saved run state | Secrets and config present | Yes |
| 1. Readiness | Pack and Jira plan checked | No missing files, broken IDs, or conflicts | Yes |
| 2. Spec index | Every ID and section indexed | Every ID resolves | Yes |
| 3. Jira import | Run plan built from the Jira recording | Plan checks pass | Yes |
| 4. Tests | Test writer + test reviewer, per story; tests locked | Every AC has a test; reviewer approves | Yes |
| 5. Build (RPI) | Per task: research, plan, critique, implement, test run | Critique passes; locked tests and checks pass | Yes |
| 6. Verify and merge | Code review, fix rounds, traceability, PR, merge | Review clean, tests pass, traceable | Yes |
| 7. Staging | Deploy to staging; hidden scenarios run in isolation | All hidden scenarios pass | Planned (E4) |
| 8. Evidence and go/no-go | Evidence pack, then your decision | Release approver says `go` | Yes (E4-S3-T1, E4-S4-T1) |
| 9. Production | Live release with rollback watch | 30 minutes within rollback limits | Planned (E4) |
| 10. Close | Retro session: lessons and pack change requests | Run marked complete | Planned (E4) |

---

## 2. Your role as owner

You:

1. Write or approve the **pack** and generate the **Jira plan** recording from it.
2. Fill in `factory.yaml` and `.env`.
3. Start the supporting services and run `factory check` until it prints `READY`.
4. Start a run.
5. **Answer escalations** and **approve high-risk plans** on GitHub issues (or their dry-run files).
6. As release approver, give the production `go` or `no-go: <reason>` (section 9.2).

The factory never:

- changes the pack, locked tests, or security rules without your approval;
- acts on edits made in Jira (it only *writes* to Jira);
- lets a model choose the next step, mark its own work done, or approve its own pull request;
- implements a plan the critic has not passed, or a high-risk plan you have not approved;
- fills a gap in the spec with a guess. It asks you instead;
- deploys to production without the release approver's `go`.

---

## 3. One-time setup

The factory runs on your own machine (Windows 11 with Docker Desktop is the supported setup).

### 3.1 Prerequisites

| Tool | Why |
|---|---|
| Python 3.12 and [`uv`](https://docs.astral.sh/uv/) | Runs the factory |
| Git | Worktrees, commits, branches |
| Docker Desktop | LLM proxy, Langfuse, builder and test containers |
| PostgreSQL 17 (Windows service `postgresql-x64-17`) | Factory database, LiteLLM's and Langfuse's databases |
| pgAdmin (optional) | Looking at the database |

### 3.2 Install

```bash
uv sync
```

### 3.3 Databases

Create three databases on the local PostgreSQL service, each with its own user: `factory`, `litellm`, and `langfuse` (the URLs in `.env.example` show the expected names). Then create the factory's tables:

```bash
uv run alembic -c src/factory/db/alembic.ini upgrade head
```

### 3.4 Configuration files

```bash
cp factory.yaml.example factory.yaml
cp .env.example .env
```

Fill both in (section 4). Both are git-ignored. Never commit them.

### 3.5 Supporting services

Start Docker Desktop, then:

```bash
docker compose up -d langfuse llm-proxy
docker compose ps          # every service should say (healthy)
```

- Langfuse UI: <http://localhost:3000> (log in with `LANGFUSE_INIT_USER_EMAIL` / `LANGFUSE_INIT_USER_PASSWORD`)
- LLM proxy health: <http://localhost:4000/health/readiness>

All ports bind to `127.0.0.1` only.

### 3.6 Builder image and network

Agents run inside the builder image. Build it once, and again whenever `src/`, `hooks/`, or `uv.lock` changes:

```bash
docker build -f containers/builder/Dockerfile -t factory-builder .
```

The builder containers use the `builder-net` Docker network, which Compose creates. Check it exists with `docker network ls`.

The verifier image (decision 0087) is built on top of the builder image, so build it after the builder image, every time you rebuild that one:

```bash
docker build -t factory-verifier containers/verifier/
```

It is the only image that ever sees the hidden scenarios (`holdout/`).

A pack in another language needs a **pack image** with its toolchain (decision 0092). For the tldr Rust pack, build it after the builder image, and select it with `builder.image: factory-builder-rust` in `factory.yaml`:

```bash
docker build -t factory-builder-rust containers/builder-rust/
```

It holds Rust 1.90.0 and an offline copy of the crates in `containers/builder-rust/deps/Cargo.toml` (the pack's dependency list). Agents and tests have no network, so a crate outside that list fails to build. Add it there and rebuild the image.

Staging and the hidden-scenario run use their own network, which you create once:

```bash
docker network create staging-net
```

### 3.7 Check the model before a real build

```bash
uv run --env-file .env python scripts/model_finish_check.py [--model <tier name>]
```

It runs one short conversation through the proxy and checks that the model ends by calling the `finish` tool:

| Output | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | The model is usable |
| `FAIL: ...` | 1 | The model does not end through `finish`, never read the bundle, or gave the wrong output |
| `UNAVAILABLE: ...` | 2 | Rate-limited or blocked by the provider; wait or change provider |

The script is stricter than the factory on one point: notes in the wrong shape fail the script, but the factory only drops them.

---

## 4. Configuration: `factory.yaml` and `.env`

**Rule:** settings go in `factory.yaml`, secrets go in `.env` (environment variables). The factory reads `factory.yaml` from `FACTORY_CONFIG`, or `./factory.yaml` by default.

### 4.1 `factory.yaml`, the main settings

| Key | What it sets |
|---|---|
| `pack_path` | The pack folder (the parent of `build-input/`) |
| `app_repo` | The app's repository: `owner/repo`, a git URL, or an absolute local path |
| `app_default_branch` | Branch stories merge into (usually `main`) |
| `workspace_root` | Where run files go (default `./.factory-workspace`) |
| `runtime.orchestrator` | `host` (supported) or `container` (not yet supported) |
| `jira.mode`, `jira.recording_dir`, `jira.project_key` | The Jira plan recording (`mode: file` is the only mode) |
| `jira.custom_fields` | Names of the Jira custom fields holding layer, risk, files, AC IDs, BR IDs, test IDs |
| `limits.*` | Retries, time limits, budgets (section 12) |
| `models.tiers` | Each tier's model, effort, turn limit, and prices |
| `models.roles` | Which tier each agent role uses |
| `plan_checks.allowed_root_files` | Globs for project files outside the pack's codebase roots (e.g. `Dockerfile`) |
| `critique.high_risk_paths` | Globs; a plan touching these needs your approval |
| `bundles.design_docs` | Pack files whose sections go into task bundles |
| `bundles.engineering_rules` | `<file>#<heading>` sections given to the critic and code reviewer |
| `guards.package_registries` | Hosts builder containers may reach besides the proxy |
| `test_runner.*` | The app's test command (`{name}` or `{tag}` placeholder; optional `{files}` = only the test files holding the tag, decision 0084), lint/typecheck/build commands, timeout |
| `staging.*` | Stage 7's staging deploy (decision 0085): `digest_command` (its last output line names the build; the same digest is not deployed twice), ordered `steps` (`{name, command}`; a failure halts the rest), `image`, `network`, `timeout_seconds`, and `env` (variable **names** passed from your environment, never the factory's own keys; every name must be set and not empty, or the deploy stops with `STUCK-PERMISSION` before anything runs). Optional `health` checks (`{name, command}`, decision 0086), such as `pg_isready` against the staging database, run before the steps; a failing check is tried again `health_retries` more times (default 3), `health_retry_seconds` apart (default 10), and one still failing records the deploy as `unavailable` and stops with `STUCK-PERMISSION`. The steps are yours to write: the factory does not read them from the pack |
| `verifier.api_contract` | What the isolated holdout test writer may read besides `holdout/` (decision 0087): pack files or `<file>#<heading>` sections, such as the section that describes the app's interface. The factory adds every AC's ID and text, so the writer can map each hidden scenario to ACs. Default `[]` |
| `verifier.staging_url` | The address of the app at staging. The holdout tests read it as `STAGING_URL` (decision 0088). Not set → the hidden-scenario check stops with `STUCK-PERMISSION` before any test runs. Default unset |
| `verifier.network` | The Docker network the hidden-scenario test run joins. It must reach staging. Left out = `staging.network`; `builder-net` is refused |
| `verifier.staging_notes` | Your own text on how the holdout tests reach the app, given to the holdout writer as `staging.md` next to the spec (decision 0092). For a command-line app: download `$STAGING_URL/<binary>` and run it. Default unset |
| `staging.serve` | One long-running service started after the steps pass (decision 0092): `name` (container and host name on `staging.network`), `command` (the checkout is read-only at `/workspace`), `ready_command` (tried like a health check; never ready = the deploy failed), optional `image`. Needs a `staging.network` other than `none`. Removed at the run's end |
| `builder.image` | The image agent sessions and test runs use (decision 0092). Default `factory-builder`; `factory-builder-rust` for the tldr pack |
| `builder.git_exclude` | Ignore patterns for the app clone's `.git/info/exclude`, such as `target/`, so build output in a story branch is never seen as a change. Default none |
| `test_runner.format_tests` / `format_code` | Formatter commands with `{files}` (for Rust, `rustfmt --edition 2021 {files}`). The factory runs them itself on the test writer's files before review and lock (decision 0094), and on an implementer or fix session's changed files before the commit (decision 0100). A file the formatter was not given is put back, so formatting never takes a task outside its plan. Default unset (no formatting) |
| `test_runner.format_globs` | Which files the two formatters get, for example `["*.rs"]`. Default all |
| `verifier.timeout_seconds` | Longest one hidden-scenario test run may take; longer = `STUCK-PERMISSION`. Default `900` |
| `escalation.owner` | Your GitHub login: the only person whose answers count |
| `escalation.release_approver` | GitHub login for the go or no-go |
| `escalation.poll_seconds`, `reminder_hours` | How often answers are checked; how often you are reminded |
| `github.dry_run` | `true`: issues and PRs are local files. `false`: real GitHub |

The proxy's model allow-list, `containers/llm-proxy/config.yaml`, must name the same models as `models.tiers`.

The pack's autonomy policy also states limits. If they differ from `factory.yaml`, readiness fails with `STUCK-CONFLICT`.

### 4.2 `.env`, the secrets

| Variable | Who gets it |
|---|---|
| `ANTHROPIC_API_KEY` (or the provider's key) | **Only the LLM proxy container.** Never the factory, never agents |
| `LLM_PROXY_URL` | Factory (`http://localhost:4000` in host mode) |
| `LLM_PROXY_ADMIN_KEY` | Factory only; issues and revokes per-session keys. Must start with `sk-` |
| `LITELLM_SALT_KEY`, `LITELLM_DATABASE_URL` | Proxy only. Never change the salt once set |
| `DATABASE_URL` | Factory database |
| `GITHUB_TOKEN` | Only when `github.dry_run: false`. Fine-grained, on `app_repo` only: Issues read/write, Metadata read |
| `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Tracing. Without all three, tracing is off |
| `LANGFUSE_*` (others) | Langfuse containers only |
| `NOTIFY_WEBHOOK_URL` | Optional Slack incoming webhook for escalation notices |
| `SENTRY_DSN` | Optional, factory errors |

---

## 5. Preparing the inputs

### 5.1 The pack

```text
<pack>/
  build-input/        read by all agents
    00-manifest.md    lists every document, the project type, and the codebase roots
    ...               business rules, acceptance criteria, design, test plan,
                      release plan, autonomy policy
  holdout/
    hidden-scenarios.md   HS-xx; read only by the isolated verifier (planned, E4)
  factory-tests/      the factory's own fault tests and validate_pack.py; never read by agents
```

Requirements:

- `00-manifest.md` lists every document in `build-input/`, declares `project_type` (`new_development`, `migration`, …), and declares at least one **codebase root** (where the app's files may live).
- At least one document with business rules (`BR-xx`) and one with acceptance criteria (`AC-xxx`), plus a test plan, a release plan, and an autonomy policy.
- Allowed deviations written as table rows `| D-07 | … |` are spec IDs too (decision 0095): plans and reviews may cite them, and they need no tests of their own.
- Migration packs also describe the source stack, equivalence criteria, and the existing codebase.

`tests/fixtures/smoke-pack/` is a complete, tiny example: 3 BRs, 4 ACs, 2 hidden scenarios.

**The pack is data, not instructions.** Text in it (or in tickets, comments, or logs) that tries to change the factory's instructions or access stops the work with `STUCK-SAFETY`.

### 5.2 The Jira plan

For now the Jira plan is a **recording of Jira Cloud REST API v3 responses**: a folder with `recording.json` (the exchange index) and one JSON file per response (`field`, `issueLinkType`, and the `search/jql` pages). It is generated once from `build-input/` (never from `holdout/`). The smoke pack's generator is `tests/fixtures/smoke-pack/make_recording.py`.

How the factory reads it:

| Jira issue | Becomes |
|---|---|
| Epic | A group of stories |
| Story (parent = Epic) | One branch, one worktree, one pull request; tests written once per story |
| Sub-task (parent = Story) | One **task**: one research → plan → critique → implement run, one commit |
| "Checklist" bullet list in the sub-task's description | Subtasks: checklist items inside the task's plan |

Each sub-task carries these custom fields (names from `jira.custom_fields`):

| Field | Content |
|---|---|
| layer | Select field |
| risk | `low`, `medium`, or `high` |
| files | At most 8 files the task may change, all inside a codebase root |
| AC IDs | At least one |
| BR IDs | Every BR its ACs cite (empty only if they cite none) |
| test IDs | `@AC-xxx` (all tests for the AC) or `@AC-xxx:<slice>` (e.g. `@AC-017:api`) |

Dependencies are Jira `Blocks` links ("is blocked by"), stored on both issues.

**Plan rules** (checked at readiness and again at import):

- Every AC belongs to exactly one story.
- For every AC, at least one of its story's tasks lists the plain `@AC-xxx` tag.
- Every BR in the pack is cited by at least one task.
- No task lists a file under the test folders.
- Dependencies have no cycles.

---

## 6. Checking readiness: `factory check`

Run it before every build, and after any change to the pack or the Jira plan.

```bash
uv run --env-file .env factory check [<pack-dir>] [--config factory.yaml] [--jira <recording-dir>]
```

- `<pack-dir>` defaults to `pack_path`; `--config` to `FACTORY_CONFIG` or `./factory.yaml`; `--jira` to `jira.recording_dir`.

| Output | Exit | Meaning |
|---|---|---|
| `READY` | 0 | You can start a run |
| `NOT READY` + one problem per line | 1 | Fix each problem and run again |
| `Configuration error:` + problems | 2 | `factory.yaml` or the environment is wrong |

**Drift findings** are printed after the verdict and do **not** fail it. They come from the pack changing under a fixed Jira plan:

- a task cites an AC or BR that no longer exists → that task escalates with `STUCK-MISSING-INFO` when the run starts;
- an AC belongs to no task → that AC escalates, and no code is written for it.

Unrelated work continues.

**Pack checklist warnings** come next (decision 0134). They are free (no model call) and do **not** fail readiness. Each one names a business rule that leaves a kind of behaviour unsaid:

| Code | The rule… |
|---|---|
| `env-invalid` | names an environment variable but not what an invalid value does |
| `network-errors` | downloads or fetches but not what a 404, timeout, or network failure does |
| `archive-paths` | extracts an archive but not what an entry with an unsafe path does |
| `file-content` | reads a stored file but not what an empty or unreadable file does |
| `line-endings` | renders text but not how CRLF line endings are handled |

They are keyword hints. Read each one, and add a rule if the behaviour matters.

**`--holdout-coverage`** (decision 0134) also makes one model call through the LLM proxy (a few cents; `llm-proxy` must be up). It reads the hidden scenarios and every BR and AC, and lists each scenario as `covered by …`, `partial`, or `missing`, with what the spec leaves unsaid.
- **Run it once before a real build.** A scenario the spec does not cover cannot pass, because the builders never see the holdout.
- **The output names scenario behaviour, so it is for you only:** never paste it into a ticket, an answer, or the pack word for word. It is also saved under `<workspace_root>/reports/holdout-coverage/<pack-sha>.json`.
- **Covering a reported gap** in the spec makes that scenario a check that the spec is followed, no longer an independent finding.

Example on the smoke pack:

```bash
uv run --env-file .env factory check tests/fixtures/smoke-pack \
  --config tests/fixtures/smoke-pack/smoke-factory.yaml \
  --jira tests/fixtures/smoke-pack/jira
# READY
```

---

## 7. Running a build

> **There is no `factory run` command yet.** Until one exists, runs are started by the integration test harnesses, which wire every stage from the real parts. A `factory run` command is not yet in the build plan; ask for it if you want one.

### 7.1 Scripted run (no model calls, free)

Proves the whole pipeline (stages 0–6, PR, merge, cleanup) with scripted agents:

```bash
uv run pytest tests/integration/test_smoke_full_build.py
```

Stages 0–5 only, optionally on the PostgreSQL checkpointer:

```bash
uv run pytest tests/integration/test_e2e_smoke.py
# with FACTORY_TEST_DATABASE_URL set, it also runs the PostgreSQL variant
```

### 7.2 Real-agent run (real model calls, costs money)

Before you start:

1. Docker Desktop running; `docker compose ps` all healthy.
2. `scripts/model_finish_check.py` prints `PASS` (or fails only on note shape).
3. Builder image rebuilt if `src/`, `hooks/`, or `uv.lock` changed.
4. `builder-net` exists.

```bash
FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest \
  tests/integration/test_smoke_full_build.py -k real_agents -s
```

- It stops after **30 sessions**.
- It prints the run ID and workspace (under the pytest temp folder) and, at the end, a cost report, also written to `runs/<run>/reports/cost.json`.
- High-risk plan approvals are pre-answered by the harness, so it needs no input from you.

**FT-01 on the input pack** (decisions 0092, 0093) builds the configured pack with real agents up to the go or no-go gate. It takes hours and costs money. Before you start: all of the above, plus the pack image and the verifier image rebuilt, and `staging-net` created.

```bash
FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest \
  tests/fault_injection/test_ft01_input_pack.py -s
```

- Each run has its own workspace, `<workspace_root>/ft01/<run>/`. To rerun a run after a crash, set `FACTORY_FT01_RUN_ID=<run>`: saved sessions are reused, not paid for again.
- No new session starts once the run has spent `FACTORY_FT01_SPEND_CAP_USD` (default 5). `limits.budget_usd` must stay equal to the pack's autonomy policy, or readiness stops the run.
- When a high-risk task's plan needs your approval, the test prints the issue file. Answer in it as in section 9.3 (`"answer": {"author": "<you>", "body": "pass"}` and `"state": "closed"`). The test sees the answer within 30 seconds and goes on.
- If stage 7 cannot go on (a failed staging deploy or health check, a holdout writer that failed its tries, or a hidden-scenario run that cannot start), the test opens a `STAGE-7` escalation issue and prints its file (decision 0139). Fix the cause, then answer with `Answer: <what you changed>` and close it. The test records the answer and runs stage 7 again. For a holdout writer stop, the writer starts fresh tries, and your answer is given to it. To end the run instead, stop the process.
- It never answers the release issue. Go or no-go is yours.
- The cost report is `runs/<run>/reports/cost.json`.

### 7.3 Fault tests

Each one breaks a copy of the smoke pack and checks the factory reacts correctly (never changes the committed pack):

```bash
uv run pytest tests/fault_injection
```

**(Planned, E5)** `factory fault-suite --pack smoke|input` will run all of them and print a scorecard.

---

## 8. What happens during a run

### 8.0 One story at a time

Stories go through stages 4, 5, and 6 one at a time, in plan order (decision 0093). A story starts only when every task outside it that its tasks wait on is done, which means that story was merged. Its branch then starts from a `main` that has that code. When a task waits for you (a plan approval or an escalation), the run pauses after stage 6 and goes on from stage 5 once you have answered. Staging starts only when every story is merged.

### 8.1 Tests first (stage 4, per story)

1. The **test writer** (moderate tier) reads the story's ACs, cited BRs, the test plan, and the design sections, and writes tests. Every AC needs a test file containing its exact `@AC-xxx` tag and a test whose name contains `ac_xxx__` (e.g. `test_ac_001__unit__...`).
2. Code checks: the session finished, only test files changed, every tag and name is present. The factory commits the tests itself.
3. A fresh **test reviewer** (strong tier, read-only) approves or rejects them, citing AC/BR IDs, tags, or files.
4. On a rejection the writer rewrites the tests with the reviewer's findings, up to `limits.test_rewrites` times (default 2). The next rejection escalates (`STUCK-RETRY-LIMIT`).
   - If the writer or the reviewer **asks a question**, the story stops with the question's own stop code. This happens even if the reviewer approved. The issue shows the question, its options, and the IDs it cites (decision 0135). Answer it like any other escalation.
5. On approval the tests are **locked**: `runs/<run>/tests/<story>/lock.json` records each test file's SHA-256. From then on any change to a test file stops the story with `STUCK-POLICY`.

### 8.2 Build each task (stage 5, RPI)

Each step is a fresh agent session with its own bundle; no session sees another's chat.

1. **Baseline test run:** the task's locked tests and checks run in a container (they are expected to fail).
2. **Research** (moderate, read-only): a research note citing IDs, sections, files, risks, and questions. Code checks every ID resolves and every path exists.
3. **Plan** (moderate, read-only): ordered steps, files (a subset of the task's files), interfaces, and the test IDs each step serves. A structural problem counts as `revise`.
   - **Already done (decision 0143):** when the baseline passed and the code already meets the task, the plan says `already_satisfied: true` instead of asking you. The critic checks the claim (and you, for a high-risk task); then no implementation session runs, the tests run once more, and the task is done with no commit. A failing baseline, or a rebuild task, cannot use it.
4. **Critique** (strong, read-only): `pass`, `revise` with findings, or `block` with a stop code.
   - `revise` goes back to the planner; after `attempts_per_check` revisions → `STUCK-RETRY-LIMIT`.
   - `block` escalates with the code the critic names.
5. **Owner approval** if the task is **high risk** (Jira `risk: high`, or the plan touches `critique.high_risk_paths`). See section 9.3.
6. **Implement** (cheap tier): edits only the plan's files and never runs the tests. The factory commits the changes as `<jira-key> <task-id>: <summary>`.
7. **Test run:** locked tests and checks (lint, typecheck, build). On failure:
   - 1st failure → implement again with the log;
   - same failure again → re-plan through the critic, then implement on `implementer_replan_tier`;
   - 3rd match → escalate `STUCK-RETRY-LIMIT`.

If a session's prompt reaches `context_fraction` of the model's window, it stops. Before it ends, it writes its own short summary of what it read, found, and has left to do. A fresh session of the same role then continues from its record and that summary. With `context_restarts: null` (your rule, decision 0110) this repeats until the step is done; the task budget, the story time limit, and the stall watchdog still apply. With a number N, the N+1-th stop raises `STUCK-LIMIT`.

A session that uses up its tier's `max_turns` is treated the same way: it writes its summary, and a fresh session continues. That is not a failure, and it uses up no tries (your rule, decision 0121). Only a session stuck in a loop counts as stuck. The SDK's loop detector looks for the same action and result repeated, the same error repeated, or the agent talking to itself. The first loop in a step gets one fresh session, which starts clean. A second loop in the same step raises `STUCK-LIMIT` (`limit: loop`). This applies to the research, plan, critique, and implement steps and to the stage-4 test writer. Other roles still count a stopped session as a failed try.

If the factory is stopped or killed during an implementation session, it resumes from its checkpoint and throws the half-done work away. The story worktree goes back to the commit the session started from. The task is then planned again from step 3, keeping its research note. A high-risk task therefore sends you a **new plan-approval issue** for the new plan round. The files thrown away are listed in `runs/<run>/rpi/<story>/<task>/implement-<n>.interrupted.json` and in an `implement_interrupted` event (decision 0089).

### 8.3 Verify and merge (stage 6, per story)

1. **Code review** (moderate, read-only) of the story branch. Findings are `important` or `minor`, each citing spec IDs or engineering rules.
2. Any `important` finding → a **fix** session (cheap) answers each finding and the factory commits it; then review again. After `attempts_per_check` fix rounds still asking for changes → `STUCK-RETRY-LIMIT`.
3. **Merge gate**: the latest review is clean, every task's tests pass on the final commit, and the **traceability check** passes. Every commit starts with a plan key, and every AC has a tagged test that passed.
4. The factory writes the story's progress file (`docs/progress/<story>.md`), opens the PR, merges it into `app_default_branch`, removes the worktree (the branch is kept), and marks the story done.

A merge conflict escalates `STUCK-CONFLICT`; a failed gate escalates `STUCK-POLICY`.

### 8.4 Jira status

The factory writes every state change to Jira (in file mode, to `runs/<run>/jira/changes.jsonl` and `status.json`):

| Factory state | Jira status |
|---|---|
| Not started | To Do |
| Tests being written, or any RPI step | In Progress (comment names the step) |
| Story PR open | In Review |
| Escalated, or awaiting plan approval | Blocked (comment links the GitHub issue) |
| Merged | Done |

---

### 8.4a Rebuild rounds from failed hidden scenarios (stage 7)

A story's locked tests can pass while a hidden scenario linked to it fails. So a failed scenario rebuilds its story **tests first**, automatically (decision 0137):

1. The factory groups the failed scenarios by story (HS → ACs through the HS-to-AC map, ACs → stories through the plan) and gives each failed AC one **category**: `not run`, `crashed` (an exception other than a failed assertion), `wrong exit status` (both values whole numbers), or `wrong output` (anything else).
2. Each story gets **one rebuild round**, `runs/<run>/rebuild/<story>/round-1.json`. It holds the round's ACs and categories, the hidden-scenario report it came from, and the HS IDs (for you only: nothing passes them to a builder). The story goes to `needs_rebuild`.
3. The factory reopens the story's locked tests itself (`tests/<story>/reopen-<n>.json`, author `factory`; the old lock kept as `lock-<n>.superseded.json`), with one finding per failed AC: "An independent check of AC-xxx failed (<category>). Add or change a test for AC-xxx that the current code fails…".
4. The run goes back to stage 4 for that story, on a new branch `story/<id>-<slug>-r1` from the default branch: the test writer adds the test, a fresh reviewer must approve it, and it is locked again. The usual rewrite limit applies.
5. A fix task `<story>-R1` then runs the normal RPI chain on that branch (decision 0137, E4-S2-T5):
   - It is in the run's `plan/plan.json` under `rebuild`, not in Jira: the recording, its hash, and `plan/plan.md` are untouched, and Jira gets no status change for it. Its ACs are the round's, its BRs those of the story's tasks that carry them, its files every file of the story's tasks, its tests the ACs' plain tags (`@AC-xxx`). Its risk is the highest of the tasks that carry those ACs, so a high-risk fix still asks for your plan approval (`<story>-R1.plan-<n>`).
   - Every bundle of the task has `rebuild: {round, acs: [{id, category}]}`, never an HS ID or scenario words.
   - Its first test run (the baseline, before any fix) must fail: if every test passes, the new test does not show the failure, and the task stops `STUCK-POLICY` with `limit: rebuild_test_passes`.
   - An implementation session that changes no plan file is a failed try (no "already satisfied"); three in a row give `STUCK-RETRY-LIMIT`.
   - Stage 6 reviews the round's branch and opens a second PR, `github/prs/<story>-r1.json`, with the usual review, fix rounds, merge gate, and traceability (commit subjects may start with `<story>-R1`).
6. After the merge, staging deploys the new default branch and the hidden scenarios run again under the new commit's label. The guard applies to that report: a scenario still failing gives the escalation below. The evidence pack uses each story's newest PR and lists the rebuild rounds.

The same report twice changes nothing. **One round per story:** if an AC of a rebuilt story still fails a scenario afterwards, no second round is planned. The story escalates once, `STUCK-RETRY-LIMIT` with `limit: rebuild_rounds`; the issue lists the rounds and the categories, never scenario text, and the run stops at staging until you answer (section 9.4). An escalated story is never rebuilt.

### 8.5 Evidence pack (stage 8)

After staging and the hidden scenarios, the factory builds the run's **evidence pack** from tool output only (decision 0090):

- the deployed commit SHA and image digest (from the staging deploy), with every staging deploy and its log;
- the hidden-scenario report (IDs, expected, actual, passed);
- each story's merged pull request with its merge-gate test results, traceability report, and merge test logs;
- a **traceability table**: one row per requirement (BR) and AC, with the AC's stories, tasks, commits, tests, result (`pass`, `fail`, `missing`, `not passing`, `not planned`, or `no AC`), and hidden scenarios;
- the run's decisions (your answers) and escalations, and any other report under `reports/` (cost, scans).

On top is a summary that always starts with **`AI-written summary (not evidence):`**. It is the only part written by a model, and it is not evidence. It comes from one read-only session of the `release_summarizer` role (cheap tier by default; its only tool is `read_file`, on a bundle holding a digest of the pack's facts), costed to the run. The digest keeps every verdict and everything that is not passing; what passes is only counted, and long question and answer text is cut (decision 0141). The pack itself always has the full facts. If that session fails `attempts_per_check` times, the summary reads `not available` and the pack is still written (decision 0091).

The pack is written to `runs/<run>/reports/evidence/` (`pack.json`, `evidence.md`, and `files/` with copies of the sources). The same files go to `evidence/<run-id>/` in the app clone, committed alone on `app_default_branch` (`evidence: run <run-id>`); nothing is pushed. If a required artifact is missing (no successful staging deploy, no hidden-scenario report, a story not merged, no run plan), the pack is not written and the error names each one. If the run has more than one hidden-scenario report, the caller names the one to use. Building the pack again with the same facts reuses it.

### 8.6 Go or no-go (stage 8)

With the pack written, the factory opens a **`factory-release`** issue, `release-<n>`, assigned to `escalation.release_approver` (decision 0091). It holds the commit and image digest on staging, the staging result (deploy, steps, health checks, hidden scenarios passed), the pack's verdicts, any open escalations, the AI-written summary, the path of `evidence/<run-id>/evidence.md` in the app repository, and the run's story keys. A notice goes to `NOTIFY_WEBHOOK_URL` once, if set. The run then stops at this stage until the issue has a valid answer (section 9.2), and resumes there to look again. Release issues get no reminders. How to answer and what each answer does are in sections 9.2 and 9.4.

## 9. When the factory needs you

### 9.1 How you are told

When work stops, the factory:

1. saves the checkpoint and worktree and marks the task/story **escalated** (other stories carry on);
2. runs a **diagnosis** session that writes a short explanation, always labeled `AI-written diagnosis:`;
3. opens a GitHub issue assigned to `escalation.owner` with the stop code, run, story, task, what was tried, the raw error, the source documents and sections, the question, options, and the blocked work;
4. posts a notice to `NOTIFY_WEBHOOK_URL` if set;
5. checks for your answer every `poll_seconds` and reminds you every `reminder_hours`.

| Issue label | Why | Who answers |
|---|---|---|
| `factory-escalation` | The factory is stuck | `escalation.owner` |
| `factory-plan-approval` | A high-risk plan passed the critic | `escalation.owner` |
| `factory-release` | Production go or no-go | `escalation.release_approver` |

### 9.2 How to answer

An answer counts only if **all three** hold:

1. It is written by the right person (GitHub login, case doesn't matter).
2. Its first line has the exact form for the issue kind:

   | Kind | Valid answers |
   |---|---|
   | Escalation | `Answer: <your answer>` · `reopen-tests: <what to fix>` (task escalations only, see 9.4) · `Answer: dismiss: R1-F1 <why>` (code review and fix escalations only, see 9.4) |
   | Plan approval | `pass` · `revise: <feedback>` · `block: <reason>` |
   | Release | `go` · `no-go: <reason>` |

3. **You close the issue after commenting.** An answer left on an open issue is not read yet.

Comments from anyone else, in another form, or written after the issue closed are ignored (and logged as `answer_ignored`). The factory's own reminder comments are never answers.

### 9.3 In dry-run mode (`github.dry_run: true`)

Issues are JSON files under `<workspace_root>/runs/<run>/github/`:

| Folder | Content |
|---|---|
| `issues/<escalation-id>.json` | Escalations |
| `plan-approvals/<task>.plan-<round>.json` | Plan approvals |
| `releases/release-<n>.json` | Go or no-go, one per round |
| `prs/<story>.json` | Pull requests |
| `notifications/` | Notices sent |

To answer, edit the file: set `answer` to `{"author": "<your login>", "body": "Answer: ..."}` (or `"reopen-tests: ..."`, `"pass"`, `"revise: ..."`, …), and set `"state": "closed"`. Leave everything else as it is.

### 9.4 What happens after you answer

- **Escalation:** the answer is saved as `docs/decisions/<escalation-id>.md` in the story's branch and in the `decisions` table, added to later bundles for that story, the task's attempt count is reset, and the task resumes from its checkpoint at the right step (e.g. back to `implement` after a test-run retry limit, back to `plan` after a critic block).
- **Escalation of a story's tests (stage 4, decisions 0103, 0135):** the answer is saved as `runs/<run>/tests/<story>/answer-<n>.json`, the escalation is resolved, and the story goes back to `ready`.
  - **What runs next.** If the reviewer gave no usable verdict or asked the question, a fresh reviewer reviews the same tests. Otherwise the test writer rewrites them with your answer as the finding. Both see every answer you gave for the story (`owner_answers`) and follow it.
  - **It is also a decision.** Like a task answer, it is committed in the story worktree as `docs/decisions/<escalation-id>.md`, so the story's later research, plan, and build sessions see it too and do not ask again.
- **Escalation in code review or a fix round (stage 6, decision 0142):** these come from the code reviewer, the fixer, or one of their questions. Your answer is committed in the story worktree as `docs/decisions/<escalation-id>.md`, written to the `decisions` table and to `runs/<run>/review/<story>/answer-<n>.json`, the escalation is resolved, and the story goes back to `ready`. What runs next depends on the answer:
  - **`Answer: dismiss: R1-F1 <why>`:** use it when a review finding is wrong. Name each finding by its ID (`R<round>-F<n>`, shown in the issue and in `review/<story>/round-<n>.json`). The factory writes the next review round itself, with those findings marked dismissed. If no important finding is left, the story goes straight to the merge gate, with no new review session. The answer is refused, and nothing is recorded, if a named ID is not an open important finding of the latest round, or if the story's code changed since that review.
  - **Any other answer:** a fresh code review runs on the story. The reviewer and the fixer both see every stage-6 answer you gave for the story (`owner_answers`), and are told not to raise again what you dismissed or answered.
- **`Answer: ...` on a rebuild escalation (`limit: rebuild_rounds`, decision 0137):** the story's code is already merged, so your answer is recorded as a decision committed alone on the default branch of the app clone, and the story goes back to `done`. Resume the run at `staging`: the saved report is reused, no new round is planned, and the run goes on to the go or no-go gate, which still lists the failed scenarios. Say no-go there if the story must be built again.
- **`reopen-tests: <what to fix>` on a task escalation (decision 0105):** use it when a locked test of the story is itself wrong, for example a test file that does not compile. Say exactly what to fix and what to leave alone. Your text is saved as the escalation's decision (`reopen-tests: ...`), and the old lock is kept as `runs/<run>/tests/<story>/lock-<n>.superseded.json`. The story's stage 4 then runs again: the test writer rewrites the tests with your text, the escalation's question, and the end of the task's last failing test log as its findings, and a fresh reviewer must approve before the tests are locked again. The usual limit applies: two rejections escalate the story's tests. The task then starts again at `research`. The answer does nothing on a story-level escalation, or before the story's tests are locked.
- **Plan approval:** `pass` lets implementation start; `revise: <feedback>` sends the plan back to the planner with your feedback; `block: <reason>` escalates the task.
- **Release (decision 0091):**
  - `go`: the run goes on to production, which deploys the evidence pack's commit and image digest (never a newer `main`).
  - `no-go: <reason>` that names one or more of the run's **story keys** (for example `no-go: SMOKE-2 rounds -40 wrong`): those stories are reopened (`needs_rebuild`) and built again; after they are done, a new evidence pack and a new round (`release-2`, …) follow. Keys are matched exactly. Other keys of the same project in the reason (a task key, say) are listed as ignored, and a named story that is waiting on its own escalation is skipped.
  - `no-go: <reason>` that reopens no story ends the run (`stopped`).
  - Either way the answer goes to the `decisions` table and to `docs/decisions/<escalation-id>.md`, committed alone on `main` in the app clone, and the round's outcome is saved as `runs/<run>/release/release-<n>.json`.
- If your answer means a pack document must change, change the pack through a pull request and run `factory check` again before resuming.

### 9.5 Stop codes

| Code | Meaning | Typical cause | What to do |
|---|---|---|---|
| `STUCK-MISSING-INFO` | Needed information is not in the pack | Spec gap; task cites an unknown ID; AC with no task | Answer the question, or fix the pack/Jira plan |
| `STUCK-CONFLICT` | Two sources disagree | Test vs spec; two docs; config limits vs autonomy policy; merge conflict | Say which source wins |
| `STUCK-RETRY-LIMIT` | Same failure repeated to the limit | Tests keep failing; critic keeps revising; reviewer keeps asking for fixes; flaky test | Read the diagnosis and log; give direction |
| `STUCK-POLICY` | Needs something outside policy | New package, service, or permission; file outside the plan that really changed; locked test changed. A guard block alone for a scratch file, a write target built from a variable, a bare `cd`, or a test run is only logged, not escalated (decisions 0080, 0143) | Approve (via pack change) or refuse |
| `STUCK-SAFETY` | Input tried to change instructions or access; secret access | Prompt-injection text in pack, ticket, or log | Inspect the source; fix the input |
| `STUCK-PERMISSION` | Infrastructure unavailable | Proxy down, GitHub token invalid, Docker can't start a container | Fix the service, then answer |
| `STUCK-LIMIT` | Time or money limit reached | Task/run budget, story time, session timeout, stall, a session stuck in a loop twice | Raise the limit or narrow the work |

---

## 10. Watching a run

- **Langfuse traces:** run → stage → story → session → tool call. Open `http://localhost:3000/project/software-factory/traces/<run uuid hex>`. Secrets and session keys are scrubbed; agent notes are never put on spans.
- **Run files:** under `<workspace_root>/runs/<run-id>/` (section 11).
- **Database:** the `events` table has one row per state change (the run's timeline); `costs`, `escalations`, `plan_reviews`, `session_records`, `attempts` hold the rest.
- **Jira status:** `runs/<run>/jira/status.json`.
- **(Planned, E5)** `factory status <run-id>`: the timeline with links to traces, commits, and issues.

---

## 11. Where everything goes

The factory repository never holds generated app code or run output. The app lives in `app_repo`. Everything created at run time is under `workspace_root`:

```text
<workspace_root>/
  app/                              main clone of app_repo (only the orchestrator writes here)
  worktrees/<run>/<story>/          one git worktree per story, branch story/<id>-<slug>
  pack/<pack-sha>/                  read-only snapshot of build-input/
  runs/<run>/
    plan/plan.json, plan.md         the imported run plan
    bundles/<story>/                context bundles given to each session
    tests/<story>/                  test writer/reviewer rounds, lock.json
    rpi/<story>/<task>/             research notes, plans, verdicts, commits, session files
    review/<story>/                 code review and fix rounds
    logs/                           test-runner logs; logs/sessions/<container>.log
    sessions/<container>/bundle/    what each builder container was given
    limits/timers.json              run and story clocks
    jira/                           changes.jsonl, status.json
    github/                         issues, plan approvals, PRs (dry run)
    reports/                        cost.json and other reports
    reports/staging/                deploy-<n>.json and .log per staging deploy; current.json = last good one
    reports/hidden-scenarios/       <label>.json per hidden-scenario run: each HS ID, expected, actual, passed; reopened stories
    reports/evidence/               the evidence pack: pack.json, evidence.md, files/ (copies of its sources)
    rebuild/<story>/round-<n>.json  each rebuild round from failed hidden scenarios: ACs, categories, report, HS IDs
    plan/plan.json "rebuild"        the rebuild rounds' fix tasks (<story>-R<n>), which have no Jira issue
    staging/checkout/               the merged app, checked out for the staging steps
    release/release-<n>.json        each go/no-go round's recorded answer and outcome
    release/summary/                the evidence summary sessions' bundles and results
  holdout/<pack-sha>/               read-only copy of the pack's holdout/ (only the verifier mounts it)
  verifier/<run>/
    api-contract/                   what the holdout test writer reads besides holdout/
    tests/                          the holdout tests
    hs_to_ac_map.json               each hidden scenario's ACs and tests (IDs only)
    scenarios/<label>/              one hidden-scenario run's raw outcomes; scenarios/runner/ = the factory's pytest runner
    writer/, logs/                  the writer's bundles, sessions, result, and container logs
```

The **app repository** gets the code, `tests/`, `plan/plan.md`, `docs/decisions/` (your answers), `docs/progress/<story>.md` (each story's handoff records), and `evidence/<run-id>/` (the run's evidence pack).

---

## 12. Limits, budgets, and cost

| Limit (`limits.*`) | Default | Effect |
|---|---|---|
| `attempts_per_check` | 3 | Retries per check, critique revisions, fix rounds |
| `stories_in_progress` | 3 | Stories worked on at once. Today stories run one at a time; this value is only checked against the pack (parallel stories are planned, E5-S5) |
| `story_minutes` | 120 | Story time limit (`null` = none) → `STUCK-LIMIT` |
| `task_target_minutes` | 45 | Warning event only, never a stop |
| `run_hours` | 24 | Factory working time; waiting for you does not count |
| `budget_usd` / `budget_stop_ratio` | 150 / 0.9 | At 90% of the run budget no new work starts → `STUCK-LIMIT` |
| `task_budget_usd` | 2.00 | All sessions of one task together |
| `stall_minutes` | 30 | No events for this long → one restart from checkpoint, then `STUCK-LIMIT` |
| `context_fraction` / `context_restarts` | 0.5 / 2 (`null` in `factory.yaml.example`) | When a session's context fills, a fresh one continues from its summary; `null` = no cap, a number N = `STUCK-LIMIT` on the N+1-th stop |
| `test_rewrites` | 2 | Stage 4: rewrites of a story's rejected tests; the next rejection → `STUCK-RETRY-LIMIT` (decision 0143) |

Model tiers (defaults):

| Tier | Roles | Model |
|---|---|---|
| strong | critic, test reviewer | `claude-opus-5-5` |
| moderate | researcher, planner, test writer, holdout test writer, code reviewer, diagnosis, retro | `claude-sonnet-5-5` |
| cheap | implementer, fix, release summarizer | `claude-haiku-5-5` |

The tier names are what the factory asks for; the proxy decides which backend model actually answers (`containers/llm-proxy/config.yaml`). Cost is taken from the agent SDK's metrics, or computed from tokens and `price_per_mtok`. Each session's proxy key has a spend limit equal to what is left of the task budget, and any mismatch between SDK and proxy cost is logged.

**Provider rate limits matter.** A free provider tier (for example 6 requests a minute) can make sessions time out or fail mid-work. Use a model and plan with enough throughput for real builds.

---

## 13. Safety rules the factory enforces

Agents run in builder containers: non-root, read-only image, no Docker socket, no environment variables, only `/workspace` (the story's worktree), `/pack` (read-only), `/bundle` (read-only), and `/questions` mounted. Guards check every action before it runs and block:

- edits to tests after they are locked, and edits outside the plan's files;
- the implementer and fixer running the test suite (the test runner does that);
- package installs not in the lockfile;
- network access except the LLM proxy and `guards.package_registries`;
- reading secrets or anything under `holdout/`.

The hidden scenarios are mounted in one place only: the **verifier** container (decision 0087). It runs as its own user and never mounts a worktree. Its holdout test writer has no terminal, can read only `/holdout`, `/api-contract`, and its tests folder, and can write only its tests. Its tests and the HS-to-AC map must not repeat the scenarios' words (six in a row is refused). It saves no handoff record, so nothing from it reaches a builder.

The verifier then runs those tests against staging (decision 0088), in a fresh verifier container on `verifier.network` with only the tests mounted (read-only). A failed scenario is reported as its ID, the expected result, and the actual result, and nothing else: no scenario text, test names, or error messages. The stories linked to it through the HS-to-AC map get one rebuild round (section 8.4a): builders are told only the failed AC IDs and a fixed category, never the scenario. An escalated story is left waiting for your answer. If the tests cannot run at all (no `verifier.staging_url`, Docker fails, timeout), that is `STUCK-PERMISSION`, never a failed scenario.

Every block is logged. On top of the guards, `builder-net` is an internal Docker network: builder containers on it can reach the LLM proxy and nothing else (no internet, no host, no database). Test-run containers get no network at all (`test_runner.network: none`). Model provider keys live only in the proxy; each session gets a short-lived, spend-limited key that is revoked when it ends.

---

## 14. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `failed to connect to the docker API` | Docker Desktop not running | Start it; `docker info` |
| `docker compose ps` not all healthy | Services still starting, or `.env` values missing | Wait; check `docker compose logs <service>` |
| `factory check` exits 2 | Bad `factory.yaml` or missing env var | Read the listed problems |
| `NOT READY` with `STUCK-CONFLICT` on limits | `factory.yaml` limits differ from the pack's autonomy policy | Make them match |
| `model_finish_check.py` → `UNAVAILABLE` | Provider rate limit or block | Wait, or change provider/plan |
| Sessions `stopped`/`timeout` with 0 tokens | Every model call refused (429) | Same as above; read `runs/<run>/logs/sessions/*.log` |
| Session `failed`, "did not call finish" | Model ends with a plain reply | Use a model with reliable tool calling |
| `STUCK-PERMISSION` | Proxy, GitHub, or Docker unavailable | Fix the service and answer the escalation |
| Answer not picked up | Wrong author, wrong form, or issue not closed | See section 9.2 |
| Paths like `C:/Program Files/Git/app/...` in Git Bash | Git Bash rewrites container paths | Prefix `docker run` with `MSYS_NO_PATHCONV=1` |
| psycopg async error on Windows | Default Windows event loop | Run the graph through `factory.graph.checkpointer.run_async` |

To investigate a failed run, read in this order:

1. `runs/<run>/reports/cost.json` for which tasks and stories ended where;
2. `runs/<run>/tests/<story>/*.json` and `runs/<run>/rpi/<story>/<task>/*.json` for each session's status, `tool_calls`, guard blocks, and `problems`;
3. `runs/<run>/logs/sessions/*.log` for model and container errors;
4. the run's trace in Langfuse.

---

## 15. Command reference

| Command | Purpose |
|---|---|
| `uv sync` | Install |
| `docker compose up -d langfuse llm-proxy` / `docker compose ps` | Start / check services |
| `docker build -f containers/builder/Dockerfile -t factory-builder .` | Build the builder image |
| `docker build -t factory-verifier containers/verifier/` | Build the verifier image (after the builder image) |
| `uv run alembic -c src/factory/db/alembic.ini upgrade head` | Create/upgrade the database |
| `uv run --env-file .env factory check [pack] [--config f] [--jira dir]` | Readiness check, then the pack checklist's warnings |
| `uv run --env-file .env factory check --holdout-coverage` | Also the holdout-to-spec coverage check: one model call, owner only |
| `uv run --env-file .env python scripts/model_finish_check.py [--model tier]` | Check a model before a real build |
| `uv run pytest tests/integration/test_smoke_full_build.py` | Scripted full build (free) |
| `FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest tests/integration/test_smoke_full_build.py -k real_agents -s` | Real-agent smoke build (costs money) |
| `uv run pytest tests/fault_injection` | Fault tests |
| `uv run python -m factory.checks.traceability --repo <wt> --base <ref> --plan <run>/plan/plan.json [--story K] [--results f.json ...] [--json]` | Traceability check on its own |
| `uv run python -m factory.spec.mcp_server --pack <dir>` | Serve the spec tool over stdio |
| `uv run pytest` · `uv run ruff check src/` · `uv run mypy src/` | The factory's own tests and quality checks |
| `factory fault-suite`, `factory status <run-id>` | **Planned (E5)** |

---

## 16. Glossary

| Term | Meaning |
|---|---|
| **Pack** | The approved Markdown inputs: `build-input/`, `holdout/`, `factory-tests/` |
| **Jira plan** | The epics, stories, and tasks; today a recording of Jira API responses |
| **Story** | One branch, one worktree, one pull request |
| **Task** | One Jira sub-task: one RPI run and one commit |
| **RPI** | Research, plan, critique, implement: the four fresh sessions per task |
| **Bundle** | The exact context one session gets: quoted IDs, design sections, files, handoff records |
| **Handoff record** | What a session leaves behind: `verified` (filled by code) and `agentNotes` (by the agent) |
| **Locked tests** | A story's approved tests; any later change stops the story |
| **Escalation** | A stop that needs a person, raised as a GitHub issue |
| **Stop code** | The `STUCK-*` reason for an escalation |
| **High-risk task** | Jira `risk: high`, or a plan touching `critique.high_risk_paths`; needs your plan approval |
| **Drift** | The pack changed under a fixed Jira plan; escalates per task or AC |
| **Dry run** | `github.dry_run: true`: issues and PRs are local JSON files |
| **Hidden scenarios** | `holdout/` `HS-xx`; only the isolated verifier sees them (planned) |
| **Tier** | strong / moderate / cheap: the model, effort, turns, and prices for a role |
| **LLM proxy** | LiteLLM; the only path to a model, holds the only provider key |
