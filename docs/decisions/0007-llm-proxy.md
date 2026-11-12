# 0007 · Every model request goes through an LLM proxy

- Date: 2026-11-12
- Status: Accepted (owner), including the product: LiteLLM Proxy (answers Q9)
- Brief sections: 4, 6, 7.7, 7.16, 7.17, 8, 9
- Answers: open question Q8

## Context

The preliminary OpenHands check (decision 0003) found that with a Docker workspace the agent loop, and so its model calls, appears to run inside the builder container, where the agent has a terminal. Forwarding the real model API key there would expose it.

## Decision

- **Every model request, from every agent role and from any factory code, goes through a self-hosted LLM proxy.** Nothing calls a model provider directly, and there is no direct fallback if the proxy is down (escalate with `STUCK-PERMISSION` after bounded retries).
- Only the proxy holds `ANTHROPIC_API_KEY`. The orchestrator holds `LLM_PROXY_ADMIN_KEY` and issues one **session key per agent session**: allowed only the tier models, spend-limited to what remains of the task budget (capped by the run budget), and revoked when the session ends or its TTL expires.
- The OpenHands `LLM` uses the proxy as `base_url` and the session key as `api_key`.
- The proxy runs as a Docker container on the owner's machine, with its port on `127.0.0.1` only (decision 0008).
- Builder and verifier containers reach the proxy on an internal Docker network; their only other egress is the package registries.
- The proxy's per-key spend is a second, independent enforcement of the cost limits and is reconciled with the SDK's cost metrics.

## Product

LiteLLM Proxy, self-hosted, approved by the owner on 2026-11-12 (answers Q9). OpenHands already calls models through LiteLLM. E0-S4-T1 pins the image version and confirms its admin, key, and spend-limit APIs from its docs for that version before use (rule 1.4).

## Why

Owner's choice. It keeps the real key out of every container, gives one place to enforce model allow-lists and spend limits, and supports the cost goal in decision 0004.
