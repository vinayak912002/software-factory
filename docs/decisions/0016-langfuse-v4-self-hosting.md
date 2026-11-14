# 0016 · Langfuse v4.70.1, self-hosted in Docker Compose

- Date: 2026-11-14
- Status: Accepted (confirmed from the pinned version's files, rule 1.4)
- Brief sections: 4, 6, 7.11
- Task: E0-S4-T1
- Builds on: decision 0015 (Langfuse's database is `langfuse` on the Windows service)

## Context

E0-S4-T1 pins a Langfuse version and confirms which stores it needs. The plan expected Langfuse v3. On 2026-11-14 the current major is **v4** (latest v4.80.0, 2026-11-13); v3 still gets patch releases (v3.227.1).

## Decision

- **Pin Langfuse v4.70.1** (released 2026-10-26, about three weeks before this task), both images by tag and digest:
  - `docker.langfuse.com/langfuse/langfuse:4.70.1@sha256:71b04842ecff8fe0dd15c7bbb1acd6e0555735e393a8108c43feb4b8d0adf9e6`, Compose service `langfuse` (web)
  - `docker.langfuse.com/langfuse/langfuse-worker:4.70.1@sha256:3976a73de84a29999ff4573398e240127b8a92012421ce5eec61cd57f087d8ca`, Compose service `langfuse-worker`
- **Stores, confirmed from `docker-compose.yml` at tag `v4.70.1`.** These are the same as in v3. PostgreSQL is the Windows service, at `host.docker.internal:5432/langfuse`. The rest run in Compose and publish no ports:
  - ClickHouse `clickhouse/clickhouse-server:25.12.11.4` (the upstream file uses `25.12`)
  - Redis `redis:7.4.12` (upstream: `redis:7`), with a password
  - MinIO `cgr.dev/chainguard/minio`, pinned by digest `sha256:ddfab4c402bf32e7701600d16d8c40dbccfab4c4e5340eef4c324394349c7926` because Chainguard's free images only publish `latest`
- **Not used:** the v4 `langfuse-ai-gateway` service, because all model traffic goes through LiteLLM (decision 0007), and the upstream `postgres` service (decision 0015).
- **Env vars** come from the upstream file at `v4.70.1`, with every `# CHANGEME` secret taken from `.env` (`LANGFUSE_*`). `TELEMETRY_ENABLED=false` and `AUTH_DISABLE_SIGNUP=true` are set.
- **Headless first start.** The `LANGFUSE_INIT_*` variables create the org and project `software-factory`, with API keys `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` from `.env`, and an owner login `LANGFUSE_INIT_USER_EMAIL` / `LANGFUSE_INIT_USER_PASSWORD`.
- **Media uploads are off.** Langfuse hands browsers presigned MinIO URLs for media, and MinIO publishes no port. The factory sends text traces only, so this is not needed. Publishing MinIO on `127.0.0.1:9090` would turn it on later.
- **Health checks.** The web service answers `GET /api/public/health` (`{"status":"OK","version":"4.70.1"}`) and the worker answers `GET /api/health`, both on the container's `$HOSTNAME`. The app does not listen on `127.0.0.1` inside the container.

## Why

v4 is the current major and uses the same stores as v3, so the plan doesn't change. A release about three weeks old is less likely to ship regressions than one from the day before. Images are pinned by digest so `docker compose pull` can't change them.
