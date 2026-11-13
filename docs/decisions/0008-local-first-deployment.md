# 0008 · Local development first

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 4, 6, 7.13, 7.17
- Replaces: the §4 line "Run everything with Docker Compose on one Linux VM"
- Changed by: decision 0015 (PostgreSQL is the owner's Windows service, not a Compose service; `container`-mode address `host.docker.internal:5432`)

## Context

The brief assumed one Linux VM. The owner wants the factory developed and run on their own machine first (currently Windows 11 with Docker Desktop).

## Decision

- **The MVP runs on the owner's machine.** A shared server or VM is a later option and out of MVP scope. Nothing in the factory may assume a VM, a fixed absolute path such as `/srv/factory`, or a Linux host.
- **Supporting services run in Docker on that machine**, started with `docker compose`: PostgreSQL, Langfuse, and the **LLM proxy** (LiteLLM, decision 0007). The proxy is always a container on the owner's machine; the real `ANTHROPIC_API_KEY` lives only in that container's environment.
- **The orchestrator (the `factory` CLI) runs in one of two modes**, set by `runtime.orchestrator` in `factory.yaml`:
  - `host` (default): run directly on the machine with `uv run factory …`. It reaches the services on `localhost`.
  - `container`: run as the `factory` Compose service, started only when the `container` Compose profile is enabled. It reaches the services by Compose service name.
- **Builder and verifier containers** run on the same local Docker engine in both modes and always reach the proxy at `http://llm-proxy:4000` on the internal `builder-net` network.
- **Ports are published on `127.0.0.1` only** (PostgreSQL, Langfuse, LLM proxy), never on all interfaces, so nothing is reachable from the network.
- **`workspace_root` defaults to `./.factory-workspace/`** (ignored by git). `/srv/factory` is only an example for a later server setup.

| Who connects | LLM proxy | PostgreSQL |
|---|---|---|
| Orchestrator, `host` mode | `http://localhost:4000` | `localhost:5432` |
| Orchestrator, `container` mode | `http://llm-proxy:4000` | `postgres:5432` |
| Builder and verifier containers | `http://llm-proxy:4000` (on `builder-net`) | no access |

## Open points (decided in the tasks named, not guessed)

- **`container` mode paths and Docker access.** An orchestrator inside a container must give Docker *host* paths when it mounts worktrees into builder containers, and it needs access to the Docker engine. E1-S6-T1 confirms how to do this on Docker Desktop and records it in a decision record. Until then, `host` is the supported mode, and every E0–E3 "done when" check runs in `host` mode. Builder containers still never get the Docker socket (§9).
- **Windows host paths.** Factory code uses `pathlib` and never builds paths from strings, so `host` mode works on Windows and Linux. Paths inside containers (`/workspace`, `/pack`, `/bundle`) stay Linux paths.

## Why

Owner's choice. Local first keeps the setup cheap and fast to change while the factory is built, and keeps the proxy and its key on a machine the owner controls.
