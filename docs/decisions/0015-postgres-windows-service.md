# 0015 · PostgreSQL runs as the owner's Windows service, not in Docker Compose

- Date: 2026-11-13
- Status: Accepted (owner)
- Brief sections: 4, 6, 12 (E0 row)
- Changes: decision 0008. PostgreSQL is no longer a Compose service; its address in `container` mode changes; its port can no longer be limited to `127.0.0.1`.
- Changed by: decision 0018 (Docker Desktop connections arrive from `127.0.0.1`; no subnet entry and no firewall rule; `pg_hba.conf` loopback-only is the guard)

## Context

E0-S3-T2 used the owner's Windows service `postgresql-x64-17` (PostgreSQL 17, port 5432). E0-S4-T1 planned a `postgres:17` Compose service on the same port, so the two would clash. The owner chose to keep the Windows service only. Langfuse needs a PostgreSQL database of its own too.

## Decision

- **No PostgreSQL in `docker-compose.yml`.** The factory's database is the owner's Windows service `postgresql-x64-17`, database `factory`, role `factory`. There is no `postgres` service and no `pgdata` volume.
- **Langfuse uses the same Windows service**, through its own role and database (`langfuse` / `langfuse`), never the `factory` database. The owner creates them, as they did `factory`. The Langfuse container reaches the server at `host.docker.internal:5432`.
- **Langfuse's other stores stay in Compose.** If the pinned Langfuse version needs ClickHouse, Redis, or a blob store (Langfuse v3 does), they run as Compose services with no published ports. E0-S4-T1 confirms this from the pinned version's docs.
- **Addresses** (replaces the PostgreSQL column of decision 0008's table):

| Who connects | PostgreSQL |
|---|---|
| Orchestrator, `host` mode | `localhost:5432` |
| Orchestrator, `container` mode | `host.docker.internal:5432` |
| Langfuse container | `host.docker.internal:5432` (database `langfuse`) |
| Builder and verifier containers | no access |

- **Network exposure.** Traffic from Docker Desktop containers to `host.docker.internal` does not arrive from `127.0.0.1`, so PostgreSQL cannot be limited to localhost. Instead:
  - `pg_hba.conf` allows the `factory` and `langfuse` roles only from `127.0.0.1/32`, `::1/128`, and the Docker Desktop subnet, with `scram-sha-256`.
  - A Windows Firewall rule blocks inbound TCP 5432 from all other addresses.
  - E0-S4-T1 finds the source address that Docker Desktop containers actually use and records it in the setup notes.
- **Builder and verifier containers still get no database access.** Neither gets database credentials. Containers that can reach package registries can usually reach the host too, so E0-S4-T1 tests whether a container on `builder-net` can open `host.docker.internal:5432`. If it can, E0-S4-T1 records how that is blocked, or raises it as an open question.
- The other rules of decision 0008 are unchanged: Langfuse and the LLM proxy publish ports on `127.0.0.1` only, and the proxy alone holds `ANTHROPIC_API_KEY`.

## Why

Owner's choice. The Windows service already holds the migrated schema from E0-S3-T2. One PostgreSQL server avoids the port 5432 clash and a second server to manage.

## Effect

- Plan: E0-S4-T1 is retitled and its goal, done-when, and subtasks are rewritten (no `postgres` service; Langfuse on the Windows service; firewall and `pg_hba.conf` check). E5's README subtask now describes the Windows service, not a container.
- Brief: §4, §6, and the §12 E0 row point here.
- `.env.example`: the `container`-mode `DATABASE_URL` uses `host.docker.internal`.
