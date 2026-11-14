# 0017 · LiteLLM Proxy v1.108.8-lts: config, health, admin key, and session-key API

- Date: 2026-11-14
- Status: Accepted (owner, for the database; API confirmed from the pinned image, rule 1.4)
- Brief sections: 4, 6, 7.16, 7.17
- Task: E0-S4-T1
- Builds on: decisions 0007 (LLM proxy), 0015 (Windows PostgreSQL service), 0018 (PostgreSQL network guard)

## Image

`ghcr.io/berriai/litellm:v1.108.8-lts@sha256:f0c49f0b498b57853ca8fb56fb002a275ac9e84ae460f8646b79c1332d55f7ec`. Inside, the package is `litellm` 1.108.8, on Wolfi, with Python at `/app/.venv/bin/python3`. The image has no `curl` or `wget`. It is the latest patch on the `-lts` track (1.108.x, line first released 2026-11-04).

## Database (owner's choice, 2026-11-14)

Virtual keys need a PostgreSQL database (LiteLLM docs, "Virtual Keys": "Need a postgres database"; set `DATABASE_URL`). The owner chose **role and database `litellm` on the Windows service `postgresql-x64-17`**, the same pattern as `langfuse` (decision 0015). The container reads it as `DATABASE_URL`, taken from `.env`'s `LITELLM_DATABASE_URL` (`host.docker.internal:5432/litellm`). It is never the `factory` database.

## Confirmed API (from the image's own `GET /openapi.json` and the LiteLLM docs)

- **Config.** `--config <file>` with `model_list[]`, each entry `{model_name, litellm_params: {model: anthropic/<id>, api_key: os.environ/ANTHROPIC_API_KEY}}`. `os.environ/<VAR>` reads an env var. File: `containers/llm-proxy/config.yaml`. There is no wildcard entry, so the allow-list is exactly `models.tiers` (checked by `tests/unit/test_llm_proxy_config.py`).
- **Admin key.** Env `LITELLM_MASTER_KEY`, which must start with `sk-`. It holds the value of `LLM_PROXY_ADMIN_KEY`. Admin calls send `Authorization: Bearer <master key>`. `LITELLM_SALT_KEY` encrypts credentials stored in the database and must not change once set.
- **Health.** No auth on `GET /health/liveliness` or `GET /health/readiness`. Readiness returns 200 `{"status":"healthy","db":"connected"}`, or 503 when the configured database is unreachable. `GET /health` needs a key, and it calls the providers. The Compose health check uses `/health/readiness`.
- **Issue a session key.** `POST /key/generate` (`GenerateKeyRequest`). The fields we use are `models: list[str]`, `max_budget: float` (USD), `duration: str` (for example `"180m"`), `key_alias: str` (≤255 chars), `metadata: object`, and `budget_duration: str|null`. Response schema: `GenerateKeyResponse`.
- **Revoke.** `POST /key/delete` with `{"keys": [...]}` or `{"key_aliases": [...]}` (`KeyRequest`). `POST /key/block` with `{"key": ...}` disables a key without deleting it.
- **Spend.** `GET /key/info?key=<sha256 of the key>`. The spec says to pass the hash so the raw key stays out of URLs and logs. `info.spend` is in USD.
- **Prices.** The image's `litellm.model_cost` has `claude-opus-5-5` 4e-06 / 2e-05, `claude-sonnet-5-5` 2e-06 / 1e-05, and `claude-haiku-5-5` 1e-07 / 5e-07 (USD per input/output token). These match `models.tiers.*.price_per_mtok` in `factory.yaml.example`, so proxy spend and SDK cost can be reconciled (§7.17).

E1 code that issues and revokes keys must still check these field shapes against the image's `/openapi.json` before writing the client.

## Network

`llm-proxy` joins `services-net`, which gives it egress to Anthropic and reaches PostgreSQL through `host.docker.internal`. It also joins `builder-net`, which is `internal: true`. It publishes `127.0.0.1:4000` only. Only this service has `ANTHROPIC_API_KEY`.
