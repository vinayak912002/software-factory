# 0144 · A hand-off kit: set up and test the factory on someone else's machine

- Date: 2026-12-02
- Status: Accepted. The owner asked: "I want to give this factory to someone else for testing, so make sure that when they unzip it and run it with their Claude Code, they can set up everything and run it." The mechanics are Claude's; flag if wrong.
- Task: E4-S4-T2 (outside the build plan; it changes no stage)
- Changes:
  - `docs/setup.md` (new): the steps, in order, with a check after each, and runs from free to real;
  - `scripts/doctor.py` (new): read-only checks of tools, Docker, `.env`, `factory.yaml`, the database and migrations, services, networks, images (stale against `src/`, `hooks/`, `uv.lock`), and `factory check`;
  - `scripts/make_env.py` (new): `.env` from `.env.example` with every generated secret; it never overwrites an existing file;
  - `scripts/make_handoff_zip.py` (new): tracked files plus the git-ignored tldr pack and its recording. It writes no `.env`, `factory.yaml`, run output, caches, or `.git`; refuses uncommitted tracked changes; and refuses any file holding a value of the local `.env`;
  - `factory.tldr.yaml.example` (new): the owner's tldr configuration, with the owner and repository as placeholders and `github.dry_run: true`;
  - `docker-compose.yml`: an optional `postgres` service (profile `localdb`, pinned `postgres:17.6-bookworm`, `127.0.0.1:5432`), with `containers/postgres/init.sql` creating the three databases of `.env.example`;
  - `.claude/settings.json`: the session-start hook falls back to `uv run --no-project python` when `python` is missing;
  - `scripts/session_start.py`, `CLAUDE.md` (a note under the required first line), `README.md`: someone setting up or testing follows `docs/setup.md`, not brief §13.3, and does not start the "Next task".

## Context

- The working folder holds the owner's secrets (`.env`), personal settings (`factory.yaml`), and run data.
- The example pack is git-ignored.
- The factory's database is the owner's Windows PostgreSQL service (decision 0015).
- `CLAUDE.md` sends every Claude Code session into the factory's own build process.
- A zip of the folder would therefore either leak secrets or not run, and the tester's Claude Code would start building task E4-S4-T2.

## Decision

- The kit above.
- Decision 0015 still holds for the owner. The `postgres` service is only started with `--profile localdb`, so `docker compose up -d langfuse llm-proxy` is unchanged.
- The default for a tester is a dry run (no GitHub token, answers in local JSON files).
- The owner's runs were live. A dry run of the full tldr pack with a local-path `app_repo` is supported by the code (decisions 0033, 0050, 0075) but has not been run end to end on this pack.
