# Software Factory

Builds an application from a spec pack by running Claude agent sessions under code-enforced control: a LangGraph orchestrator, OpenHands agent workers, a spec index served over MCP, and a local LLM proxy.

The design lives in [`docs/factory-brief.md`](docs/factory-brief.md); the build plan and progress log are in [`docs/build-plan.md`](docs/build-plan.md) and [`docs/build-progress.md`](docs/build-progress.md).

## Trying it on a new machine

Follow [`docs/setup.md`](docs/setup.md): install, configure, check with `scripts/doctor.py`, and run the tests from free to real. To hand the factory to someone, build a clean zip with `uv run python scripts/make_handoff_zip.py` (no `.env`, no personal `factory.yaml`, no run data; the example pack included).

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- PostgreSQL 17 as a local service, with a `factory` and a `langfuse` database (decision 0015)
- Docker Desktop (for Langfuse, the LLM proxy, and builder containers)

## Setup

```sh
uv sync
cp .env.example .env               # fill in secrets
cp factory.yaml.example factory.yaml   # fill in the <placeholders>
```

The factory runs on your own machine (decision 0008). `runtime.orchestrator: host` is the default and the supported mode for now.

## Checks

```sh
uv run ruff check src/
uv run mypy src/
uv run pytest
```
