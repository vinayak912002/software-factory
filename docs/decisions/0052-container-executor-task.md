# 0052 · A task that runs agent sessions inside the builder container

- Date: 2026-11-16
- Status: Accepted. The owner asked for it after E2-S4-T1 ("add the task before the smoke pack is tested on real API").
- Brief sections: 7.7, 7.13, 7.17
- Builds on: decisions 0026 (OpenHands runner, `SessionExecutor`), 0031 (builder image), 0032 (guards), 0042 (tool calls on traces)

## Problem

Real agent sessions run inside the builder container (decision 0026). The code that starts one there, `BuilderContainerExecutor`, is a `NotImplementedError` stub. Decisions 0026 and 0031 put it in E1-S5-T1 and E1-S6-T1, but both tasks finished without it, and no remaining task in the plan built it. E3-S7-T2's real-agent smoke build therefore could not run.

## Decision

- New task **E3-S7-T3**, "Run agent sessions inside the builder container". It comes after E3-S7-T1 and before E3-S7-T2, which now depends on it. The ID is T3 although it runs second in its story, so no existing ID changes. Work order for E3-S7: T1, then T3, then T2.
- Its tests make no real model call: the integration test runs a scripted SDK `TestLLM` in the real image. The first real-model calls stay in E3-S7-T2's real-agent smoke build.
- E3-S7-T2 now names the owner's step before that build: set `ANTHROPIC_API_KEY` in `.env` and run `docker compose up -d llm-proxy`.
- E3 now has 14 tasks.
