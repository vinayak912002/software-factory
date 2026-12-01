# Setting up and testing the software factory on a new machine

This guide is for someone who got the factory as a zip and wants to run it. A person can
follow it by hand, or ask Claude Code to: open the unzipped folder in Claude Code and say
**"Set up the factory by following docs/setup.md, and check each step."**

The full manual is `docs/user-manual.md`. This guide only lists the steps in order, with a
check after each one. `scripts/doctor.py` checks the whole machine at once, and you can
run it at any time.

> **For Claude Code:** this guide replaces the session-start steps in `CLAUDE.md`
> (`docs/build-progress.md`, brief §13.3), which are for the factory's own build. While
> setting up or testing, do not change `src/`, `tests/`, or the docs unless the person asks.
> Never print, commit, or send the values in `.env`. Ask before any step that spends money
> (steps 11.3 to 11.5) or acts on GitHub.

## 0. What you need

| | Needed for |
|---|---|
| **Windows 11 or macOS with Docker Desktop** (WSL 2 backend on Windows). Linux has not been tried: the containers reach the host as `host.docker.internal`, which Docker on Linux only provides with extra settings. | everything |
| **About 20 GB of free disk** for the images (the Rust image alone is about 4 GB) | everything |
| **Git** (on Windows, Git for Windows, which includes Git Bash) | everything |
| **[uv](https://docs.astral.sh/uv/)**: it installs Python 3.12 for the project by itself | everything |
| **An Anthropic API key** | real-agent runs only (they cost money: see step 11) |
| **A GitHub account with an empty repository and a fine-grained token** | live GitHub mode only; the default is a dry run with no GitHub at all |

The commands below are for **Git Bash** on Windows, or any shell on macOS. In Git Bash,
put `MSYS_NO_PATHCONV=1` in front of a `docker run` that names a path inside a container.

## 1. Unzip

Unzip anywhere. A path with no spaces is safest, for example `C:\factory`. Open a terminal
in the unzipped `software-factory-<commit>/` folder: every command below runs from there.

**Check:** `ls` shows `src/`, `docs/`, `examples/`, `docker-compose.yml`, and `pyproject.toml`.

## 2. Install the tools

Install Docker Desktop, Git, and uv, and start Docker Desktop. Then set a git identity if
you have none (the factory makes git commits):

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

## 3. Install the factory

```bash
uv sync
```

**Check:** `uv run python scripts/doctor.py --skip-pack-check` shows `OK` for Python, uv,
git, docker, the git identity, and the Docker daemon. The rest still fails at this point.

## 4. Create `.env`

```bash
uv run python scripts/make_env.py
```

This writes `.env` with every generated secret filled in. Two values stay empty:

- `ANTHROPIC_API_KEY`: put your key there before step 11.3 (real model calls).
- `GITHUB_TOKEN`: only for live GitHub mode (step 6).

To give the key straight away, run `uv run python scripts/make_env.py --anthropic-key sk-ant-...`.
`.env` is git-ignored. Never share it.

## 5. Start PostgreSQL

Do **one** of these:

- **No PostgreSQL on this machine (easiest):**

  ```bash
  docker compose --profile localdb up -d postgres
  ```

  It creates the `factory`, `litellm`, and `langfuse` databases that `.env` already
  points to. It uses port 5432, so do not run it beside another PostgreSQL on that port.
- **Your own PostgreSQL 17 on port 5432:** create the three users and databases from
  `containers/postgres/init.sql` (for example `psql -U postgres -f containers/postgres/init.sql`).

Then create the factory's tables:

```bash
uv run alembic -c src/factory/db/alembic.ini upgrade head
```

**Check:** the doctor shows `OK` for "factory database reachable" and "database tables at
the latest migration".

## 6. Create `factory.yaml`

```bash
cp factory.tldr.yaml.example factory.yaml
```

This is the configuration the owner used to build the example pack: a Python command-line
tool (tldr) ported to Rust, in `examples/`. Replace the three placeholders:

- `escalation.owner` and `escalation.release_approver`: your GitHub user name. In a dry
  run this is just the name you write in your answers.
- `app_repo`: where the factory builds the application.
  - **Dry run** (`github.dry_run: true`, the default): give an absolute path to an empty
    local git repository, with forward slashes:

    ```bash
    git init --initial-branch=main C:/factory-app
    ```

    and set `app_repo: C:/factory-app`. Pull requests and issues are then JSON files under
    `.factory-workspace/`, and you answer escalations by editing them (user manual §9.3).
  - **Live GitHub** (`github.dry_run: false`): create an empty **public** repository,
    set `app_repo: <user>/<repo>`, and put a fine-grained token for that one repository
    in `.env` as `GITHUB_TOKEN`. It needs Issues and Pull requests (read and write),
    Contents (read and write), and Metadata (read). The factory then opens issues and
    pull requests there, and you answer by commenting on the issues.

**Check:** the doctor shows `OK` for "factory.yaml loads", the pack, and the Jira recording.

## 7. Start the supporting services

```bash
docker compose up -d langfuse llm-proxy
docker network create staging-net
```

The first start downloads about 7 GB of images and can take several minutes.

**Check:** `docker compose ps` shows every service as `(healthy)`, and the doctor shows
`OK` for the LLM proxy, Langfuse, `builder-net`, and `staging-net`.

- Langfuse (traces of every agent session): <http://localhost:3000>. Log in with
  `LANGFUSE_INIT_USER_EMAIL` and `LANGFUSE_INIT_USER_PASSWORD` from `.env`.
- The proxy holds the only copy of your Anthropic key. Agents get short-lived keys from it.
  After you change `ANTHROPIC_API_KEY`, run `docker compose up -d llm-proxy` again.

## 8. Build the images

Build them in this order: each builds on the one before. The Rust image downloads and
vendors every crate the pack may use, so it takes 10 to 20 minutes the first time.

```bash
docker build -f containers/builder/Dockerfile -t factory-builder .
docker build -t factory-verifier containers/verifier/
docker build -t factory-builder-rust containers/builder-rust/
```

Build all three again after any change to `src/`, `hooks/`, or `uv.lock` (the doctor
warns when an image is older than them). Never rebuild while a factory run is going.

## 9. Check everything

```bash
uv run --env-file .env python scripts/doctor.py
```

**Check:** it ends with `0 FAIL`. A `WARN` for `ANTHROPIC_API_KEY` is fine until step 11.3.
The last check runs `factory check`, which must print `READY` for the pack and the Jira plan.

## 10. What the factory does, in one paragraph

You give it a **pack** (`examples/tldr-py-to-rust/tldr-py-to-rust/`: requirements,
acceptance criteria, a design, a test plan, and hidden scenarios it never shows its
builders) and a **Jira plan** (a recording in `examples/tldr-py-to-rust-jira/`). For each
story, agents write the tests first, then research, plan, critique, and implement each
task, then review and merge it. Then it deploys to a local staging container, runs the
hidden scenarios, and asks you for a release `go` or `no-go`. When it cannot go on alone,
it **escalates**: it opens an issue with a diagnosis and waits for your answer. The user
manual explains every stage (§8) and how to answer (§9).

## 11. Test it, from free to expensive

Run these in order. Each one checks more of the factory than the one before.

### 11.1 Unit and fault tests (free, about 15 minutes)

```bash
uv run pytest tests/unit tests/fault_injection -q
```

**Expected:** all pass except 2 skipped (those two need real model calls).

### 11.2 A full scripted build (free, a few minutes)

The whole pipeline (stages 0 to 6, pull request, merge, clean-up) on a small "smoke" pack,
with scripted agents and no model calls:

```bash
uv run pytest tests/integration/test_smoke_full_build.py -q
```

### 11.3 Model check (less than 1 cent)

Put your key in `.env` (`ANTHROPIC_API_KEY=...`) and run `docker compose up -d llm-proxy`. Then:

```bash
uv run --env-file .env python scripts/model_finish_check.py
```

**Expected:** `PASS`. `UNAVAILABLE` means the provider refused or rate-limited the call.

### 11.4 A real-agent build of the smoke pack (a few cents, under 30 minutes)

```bash
FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest \
  tests/integration/test_smoke_full_build.py -k real_agents -s
```

It stops after 30 sessions and writes `runs/<run>/reports/cost.json`.

### 11.5 The real thing: build the tldr port (a few dollars, several hours, needs you)

```bash
FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest \
  tests/fault_injection/test_ft01_input_pack.py -s
```

- **Cost:** the owner's last run took 298 agent sessions and 3.13 USD. All model tiers are
  served by Claude Haiku 5.5 (`containers/llm-proxy/config.yaml`). No new session starts
  after `FACTORY_FT01_SPEND_CAP_USD` (default 5) has been spent.
- **Escalations:** expect some. Each one prints `*** ESCALATION NEEDS AN ANSWER` and a
  file or issue link. Answer with `Answer: <your answer>` (or `pass` / `revise: …` /
  `block: …` for a plan approval). In a dry run, write the answer into the printed JSON
  file and set `"state": "closed"`. The run picks it up within the poll interval and goes
  on (user manual §9).
- **If it stops** (a crash, a closed laptop), run it again with
  `FACTORY_FT01_RUN_ID=<the run id it printed>`: saved sessions are reused, not paid
  for again.
- **The end:** it builds every story, deploys to staging, runs the hidden scenarios, and
  opens a release issue. `go` or `no-go` is yours. The result is the Rust `tldr` in your
  `app_repo`, with an evidence pack under `evidence/<run-id>/`.
- The test then reports `FAILED` on its strict check, which expects no escalation at all.
  That is expected while escalations happen. What matters is that the run reached the
  release gate.

## 12. When something goes wrong

- Run the doctor first: `uv run --env-file .env python scripts/doctor.py`. Each `FAIL`
  says how to fix it.
- The user manual's troubleshooting table (§14) lists known problems.
- What to send back to the owner: the run ID, `runs/<run>/reports/cost.json`, the
  terminal output, and the doctor's output. **Never send `.env`.**
