# 0042 · Tracing: one trace per run, exported to Langfuse, secrets scrubbed

- Date: 2026-11-15
- Status: Accepted. Every item was decided inside the task; **flag any that are wrong**.
- Brief sections: 7.11 (and 7.2 for the `trace_id` columns)
- Task: E1-S8-T1
- Builds on: decisions 0016 (Langfuse in Compose), 0026 (OpenHands runner), 0034 (RPI chain), 0035 (smoke run), 0041 (handoff records)

## Design

1. **One trace per run, and its ID is the run UUID.** `trace_id_for_run(run_id)` is the UUID as a 128-bit number. `trace_id_hex(run_id)` is the same ID as 32 hex digits, which is how Langfuse and the `trace_id` columns show it. A run that is resumed in a new process stays in the same trace. `factory status` (later) can link to the trace from the run ID alone.
2. **The run span's span ID is derived from the run ID** (`run_span_id` = the first 8 bytes of SHA-256 of `factory-run:<uuid>`). A custom `IdGenerator` uses the fixed IDs only while `Tracing.run` starts the run span. Each stage span names that ID as its parent, whether or not the run span is open in this process. Each drive of the run graph opens `Tracing.run` again, with the same IDs, so a resumed run sends the run span again and Langfuse keeps one run observation. A run killed before its run span ends still has stage spans in the trace. They show their parent once the resume sends the run span.
3. **Levels and where they are opened:**
   - run: `Tracing.run(run_id)`, around one `invoke` of the run graph (in the smoke run, `SmokeFactory.run_span`). The real driver (`factory run`, E2/E3) must do the same.
   - stage: `traced_stage_nodes(nodes, tracing)` wraps each stage node. The span always has the run span as its parent.
   - story: `Tracing.story(run_id, story)`, opened by the stage that works on the story. In the smoke run this is `build`. Its parent is the current span when that span is in the run's trace, otherwise the run span.
   - session: `RpiContext(tracing=)`. `RpiNodes.run_traced` wraps each `run_session` call in a span named `session <role> <task> #<n>`, with `factory.session` = the record's session name (`<run>/<story>/<task>/<role>/<n>`). A session reused from its saved file on a rerun gets no new span, so a resume never adds a second span for one session.
   - tool call: one child span per entry in `SessionResult.tool_calls`, with the start and end times the SDK recorded, created after the session returns. Langfuse observation types: `span` for run, stage, and story; `agent` for a session; `tool` for a tool call (`langfuse.observation.type`).
4. **`SessionResult.tool_calls`** (new field, default `[]`). `openhands_runner.tool_calls_from_events` reads it from the conversation's events. Each `ActionEvent` is one call. Its result is matched by `tool_call_id`: `ObservationEvent` gives `ok` or `error` (`observation.is_error`), `UserRejectObservation` gives `rejected` (for example, a guard block), and `AgentErrorEvent` gives `error`. With no result, the status is `none`. Arguments come from the tool call's JSON, or from the action if that JSON does not parse. Strings are cut at 500 characters, and credential shapes are removed at the source too, because the result is saved in the session file. **The `finish` call's arguments are left out**, because they hold the agent's notes. `ExecutionOutcome.tool_calls` carries the list from the executor to the runner. This extends the task's Files list with `agents/runner.py`, `agents/openhands_runner.py`, and `tests/unit/test_openhands_runner.py`.
5. **What a session span carries:** role, task, story, step, attempt, model tier, requested and actual model, status, cost and cost method, proxy cost, input and output tokens, files changed, checks, and the number of tool calls. All of these are tool output. **Agent notes and structured outputs are never put on a span**, because they are free text from a model (E1-S7-T3's note). A session that does not end `done` gets status `ERROR`.
6. **Scrubbing, at two points.** `Tracing.set` scrubs every attribute as it is set. `ScrubbingSpanExporter` scrubs every span again, together with its events, status text, and name, just before export, so a span written straight through the tracer is still caught. `Scrubber`:
   - Names. An attribute or argument key is replaced whole when one of its words (split on punctuation and camelCase) is, or ends in, `password`, `passwd`, `token`, `secret`, `key`, `apikey`, `credential(s)`, `authorization`, `cookie`, or `dsn`. So `api_key`, `apiKey`, `LLM_PROXY_ADMIN_KEY`, and `accessToken` are replaced. `gen_ai.usage.input_tokens` is kept, because `tokens` is a different word. Factory attributes avoid `*_key` names for that reason (`factory.story`, not `factory.story_key`).
   - Known values. Every `SecretStr` in the factory's environment (`Scrubber.from_config`), plus the Langfuse keys, is replaced wherever it appears. Values shorter than 8 characters are ignored.
   - Shapes. `Bearer`/`Basic` credentials, `sk-`/`pk-`/`rk-` keys (including `sk-lf-` and `sk-ant-`), GitHub tokens (`ghp_` and the others, `github_pat_`), Slack `xox?-` tokens, AWS `AKIA` keys, the password in `scheme://user:pass@`, and `name=value` or `name: value` where the name contains `password`, `token`, `secret`, `api_key`, `access_key`, or `private_key`.
   - Strings longer than 2000 characters are cut, so a file body does not travel whole.
7. **The factory's own `TracerProvider`.** The global OpenTelemetry provider is not set, so library spans (the SDK's, if any) are not exported through the factory's exporter by accident. `Tracing.from_config(config)` returns `None` unless `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY` are all set. When set, it exports with OTLP/HTTP protobuf to `<LANGFUSE_HOST>/api/public/otel/v1/traces` with `Authorization: Basic base64(public:secret)`, through a `BatchSpanProcessor`. The endpoint and headers are passed explicitly, so `OTEL_EXPORTER_OTLP_*` variables do not change where spans go. The caller calls `tracing.shutdown()` (or `flush()`) before exiting.
8. **`trace_id` columns** on `events` and `session_records` (migration 0003), `String(32)`, not null. They are filled on insert from the row's `run_id` by a column default (`models._run_trace_id`), so every writer (`record_event`, `save_record`, and any later one) sets them without code of its own. Rows saved before 0003 are backfilled from `run_id` exactly, because of item 1.

## Langfuse API confirmed (Langfuse 4.70.1, local Compose)

- The deployment runs in v4 "events_only" mode: `GET /api/public/traces`, `/traces/{id}`, `/sessions`, and v1 `/observations` return 404 with a message to use OTLP. `GET /api/public/v2/observations?traceId=<hex>&fields=core,basic,metadata,io` works. It returns each observation's `id` (the OTel span ID in hex), `parentObservationId`, `name`, `type` (`SPAN`, `AGENT`, `TOOL`), `metadata` (span attributes as `attributes.<name>`), and `input` (from `langfuse.observation.input`, returned as a JSON string).
- A probe of 3 spans was readable within about 2 s of the export.

## Not done here

- No span for test runs (`run_task_tests`) or bundle builds. They are not one of §7.11's five levels. A later task can add them under the story span.
- The real run driver (`factory run`) and the real stage-5 node do not exist yet, so only the smoke run opens run and story spans. The CLI must open `Tracing.run` around each drive of the graph and call `shutdown()`.
- `BuilderContainerExecutor` is still a stub. When it is built, it must return `ExecutionOutcome.tool_calls` from inside the container, as `InProcessExecutor` does.
- Metrics (§7.11's second bullet) and alerts are E5's dashboards and E2's notifications.
