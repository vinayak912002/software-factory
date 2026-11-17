"""Tracing: spans for run, stage, story, session, and tool call (E1-S8-T1, decision 0042).

Most tests run the smoke run (``test_e2e_smoke.py``) with an in-memory exporter, so they
need no network. The opt-in Langfuse test (``LANGFUSE_HOST`` and both project keys set,
e.g. ``uv run --env-file .env pytest tests/integration/test_tracing.py``) exports the same
run to Langfuse over OTLP and reads it back through Langfuse's public API.

Secrets are planted in a tool call's arguments and in the factory's environment; none
may reach an exported span.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.request
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import test_e2e_smoke as smoke
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_e2e_smoke import (  # the smoke run
    AUDIT,
    CONVERT,
    CONVERT_CODE,
    CONVERT_NOTES,
    EXPECTED_SESSIONS,
    SCRIPTS,
    STAGE4_SESSIONS,
    STORY,
    compile_smoke_graph,
    expected_record_names,
    make_factory,
    record_rows,
    run_to_end,
    stage_thread,
)

from factory.agents.fake_runner import FakeSession
from factory.config import FactoryConfig
from factory.db.models import Event, Role
from factory.graph.state import new_run_state
from factory.observability.tracing import (
    REDACTED,
    Scrubber,
    Tracing,
    run_span_id,
    trace_id_for_run,
    trace_id_hex,
)

# The smoke run's fixtures, shared with this module.
config = smoke.config
engine = smoke.engine
no_network = smoke.no_network
no_model_calls = smoke.no_model_calls

#: A secret the factory knows from its environment; it has no credential shape.
KNOWN_SECRET = "plain-known-value-4242"
BEARER = "abcDEF123456ghiJKL7890"
URL_PASSWORD = "url-pass-9876"
QUERY_TOKEN = "tok-query-5555"
RAW_API_KEY = "raw-api-key-value-31337"
SK_KEY = "sk-planted0123456789abcdef"
PLANTED = (KNOWN_SECRET, BEARER, URL_PASSWORD, QUERY_TOKEN, RAW_API_KEY, SK_KEY)
#: Agent notes are free text; none of it may be put on a span.
NOTES_TEXT = CONVERT_NOTES["followUps"][0]

CONVERT_TOOL_CALLS: list[dict[str, Any]] = [
    {
        "tool": "file_editor",
        "call_id": "call-1",
        "arguments": {
            "command": "create",
            "path": "src/tempconv/convert.py",
            "file_text": CONVERT_CODE,
        },
        "status": "ok",
        "started_at": "2026-11-15T10:00:00+00:00",
        "ended_at": "2026-11-15T10:00:01.500000+00:00",
    },
    {
        "tool": "terminal",
        "call_id": "call-2",
        "arguments": {
            "command": (
                f"curl -H 'Authorization: Bearer {BEARER}' "
                f"https://builder:{URL_PASSWORD}@example.invalid/x?token={QUERY_TOKEN} "
                f"--data {SK_KEY} # {KNOWN_SECRET}"
            ),
            "api_key": RAW_API_KEY,
        },
        "status": "error",
        "started_at": "2026-11-15T10:00:02+00:00",
        "ended_at": "2026-11-15T10:00:03+00:00",
    },
]


def traced_scripts() -> dict[tuple[str, Role, int], Any]:
    """The smoke scripts, with SMOKE-3's implementer reporting two tool calls."""
    implement = SCRIPTS[(CONVERT, Role.IMPLEMENTER, 1)]
    assert isinstance(implement, FakeSession)
    result = implement.result.model_copy(update={"tool_calls": CONVERT_TOOL_CALLS})
    return {
        **SCRIPTS,
        (CONVERT, Role.IMPLEMENTER, 1): FakeSession(result, edits=implement.edits),
    }


def with_secrets(config: FactoryConfig, **env: Any) -> FactoryConfig:
    values = {"llm_proxy_admin_key": SecretStr(KNOWN_SECRET), **env}
    return config.model_copy(update={"env": config.env.model_copy(update=values)})


@pytest.fixture
def exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def tracing(config: FactoryConfig, exporter: InMemorySpanExporter) -> Iterator[Tracing]:
    tracer = Tracing(exporter, scrubber=Scrubber.from_config(with_secrets(config)), batch=False)
    yield tracer
    tracer.shutdown()


def level(spans: list[ReadableSpan], name: str) -> list[ReadableSpan]:
    found = [s for s in spans if (s.attributes or {}).get("factory.level") == name]
    return sorted(found, key=lambda s: s.start_time or 0)


def span_id(span: ReadableSpan) -> int:
    assert span.context is not None
    return int(span.context.span_id)


def parent_id(span: ReadableSpan) -> int | None:
    return span.parent.span_id if span.parent is not None else None


def exported_text(spans: list[ReadableSpan]) -> str:
    """Everything a span carries out: names, attributes, events, status."""
    parts: list[Any] = []
    for s in spans:
        parts.append([s.name, dict(s.attributes or {}), s.status.description])
        parts.extend([e.name, dict(e.attributes or {})] for e in s.events)
    return json.dumps(parts, default=str)


# --- the scrubber ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "password",
        "db.password",
        "api_key",
        "apiKey",
        "LLM_PROXY_ADMIN_KEY",
        "github_token",
        "accessToken",
        "client_secret",
        "http.request.header.authorization",
        "sentry.dsn",
    ],
)
def test_secret_names_are_found(name: str) -> None:
    assert Scrubber.is_secret_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "factory.story",
        "factory.session",
        "factory.tool",
        "monetary",
    ],
)
def test_ordinary_names_are_kept(name: str) -> None:
    assert not Scrubber.is_secret_name(name)


def test_scrubber_removes_known_values_and_credential_shapes() -> None:
    scrubber = Scrubber([KNOWN_SECRET, "short"])
    text = scrubber.text(str(CONVERT_TOOL_CALLS[1]["arguments"]["command"]))
    for secret in (KNOWN_SECRET, BEARER, URL_PASSWORD, QUERY_TOKEN, SK_KEY):
        assert secret not in text
    assert "Bearer [REDACTED]" in text and "https://builder:[REDACTED]@" in text
    assert "token=[REDACTED]" in text
    assert scrubber.text("a short word") == "a short word"  # values under 8 chars are kept
    assert scrubber.text("password: hunter2") == "password: [REDACTED]"
    nested = scrubber.value({"args": [{"api_key": RAW_API_KEY, "path": "a.py"}]})
    assert nested == {"args": [{"api_key": REDACTED, "path": "a.py"}]}
    long = scrubber.text("x" * 5000)
    assert len(long) < 2100 and long.endswith("[5000 chars]")


def test_exporter_scrubs_attributes_set_past_the_helpers(
    tracing: Tracing, exporter: InMemorySpanExporter
) -> None:
    """A span written straight through the tracer is still scrubbed at export."""
    span = tracing.tracer.start_span("raw")
    span.set_attribute("db.password", "hunter2hunter2")
    span.set_attribute("command", f"export GITHUB_TOKEN=ghp_{'a' * 36}")
    span.set_attribute("note", f"key is {KNOWN_SECRET}")
    span.add_event("call", {"api_key": RAW_API_KEY, "detail": SK_KEY})
    span.set_status(StatusCode.ERROR, f"failed with {SK_KEY}")
    span.end()
    (out,) = exporter.get_finished_spans()
    attributes = dict(out.attributes or {})
    assert attributes["db.password"] == REDACTED
    assert attributes["command"] == "export GITHUB_TOKEN=[REDACTED]"
    assert attributes["note"] == f"key is {REDACTED}"
    assert dict(out.events[0].attributes or {}) == {"api_key": REDACTED, "detail": REDACTED}
    assert out.status.description == f"failed with {REDACTED}"


def test_trace_id_is_the_run_uuid() -> None:
    run_id = "c2e8eb11-c18f-4339-9da7-6842e21e3dbf"
    assert trace_id_hex(run_id) == "c2e8eb11c18f43399da76842e21e3dbf"
    assert trace_id_for_run(run_id) == uuid.UUID(run_id).int
    assert run_span_id(run_id) == run_span_id(uuid.UUID(run_id)) != 0
    with pytest.raises(ValueError):
        trace_id_for_run(uuid.UUID(int=0))


def test_stage_joins_its_run_with_no_run_span_open(
    tracing: Tracing, exporter: InMemorySpanExporter
) -> None:
    """A resume in a new process, or under another span, still lands in the run's trace."""
    run_id = str(uuid.uuid4())
    with tracing.stage(run_id, "build"), tracing.story(run_id, STORY):
        pass
    with tracing.tracer.start_as_current_span("unrelated"), tracing.stage(run_id, "verify"):
        pass
    spans = list(exporter.get_finished_spans())
    stages = level(spans, "stage")
    (story,) = level(spans, "story")
    assert [s.name for s in stages] == ["stage build", "stage verify"]
    for stage in stages:
        assert stage.context is not None
        assert stage.context.trace_id == trace_id_for_run(run_id)
        assert parent_id(stage) == run_span_id(run_id)
    assert parent_id(story) == span_id(stages[0])


# --- the smoke run, traced ----------------------------------------------------------------


def test_smoke_run_has_the_span_hierarchy(
    config: FactoryConfig,
    engine: Engine,
    tracing: Tracing,
    exporter: InMemorySpanExporter,
    no_network: None,
    no_model_calls: None,
) -> None:
    factory = make_factory(
        config, engine, InMemorySaver(), scripts=traced_scripts(), tracing=tracing
    )
    run_id = str(uuid.uuid4())
    run_to_end(factory, run_id)
    spans = list(exporter.get_finished_spans())

    # One trace, whose ID is the run UUID.
    assert {s.context.trace_id for s in spans if s.context} == {trace_id_for_run(run_id)}

    # run → stage → story → session → tool call
    (run,) = level(spans, "run")
    assert run.parent is None and span_id(run) == run_span_id(run_id)
    assert dict(run.attributes or {})["langfuse.trace.name"] == "factory run"
    stages = level(spans, "stage")
    assert [dict(s.attributes or {})["factory.stage"] for s in stages] == [
        "trigger",
        "readiness",
        "spec_index",
        "jira_import",
        "tests",
        "build",
    ]
    assert {parent_id(s) for s in stages} == {span_id(run)}
    (story,) = level(spans, "story")
    assert story.name == f"story {STORY}" and parent_id(story) == span_id(stages[-1])

    sessions = level(spans, "session")
    # Stage 4's story-level sessions sit under the tests stage; the tasks' under the story.
    stage4 = len(STAGE4_SESSIONS)
    assert {parent_id(s) for s in sessions[:stage4]} == {span_id(stages[4])}
    assert {parent_id(s) for s in sessions[stage4:]} == {span_id(story)}
    attrs = [dict(s.attributes or {}) for s in sessions]
    assert [
        (
            a.get("factory.task", a["factory.story"]),
            Role(str(a["factory.role"])),
            a["factory.model_tier"],
        )
        for a in attrs
    ] == (EXPECTED_SESSIONS)
    assert [a["factory.session"] for a in attrs] == expected_record_names(run_id)
    assert {a["factory.status"] for a in attrs} == {"done"}
    assert {a["langfuse.observation.type"] for a in attrs} == {"agent"}
    assert all(a["gen_ai.request.model"] and "gen_ai.usage.input_tokens" in a for a in attrs)
    implement = sessions[stage4 + 5]
    assert attrs[stage4 + 5]["factory.files_changed"] == (
        "src/tempconv/__init__.py",
        "src/tempconv/convert.py",
    )

    tools = level(spans, "tool_call")
    assert [t.name for t in tools] == ["tool file_editor", "tool terminal"]
    assert {parent_id(t) for t in tools} == {span_id(implement)}
    first, second = tools
    assert first.end_time is not None and first.start_time is not None
    assert first.end_time - first.start_time == 1_500_000_000
    assert second.status.status_code == StatusCode.ERROR
    assert dict(first.attributes or {})["langfuse.observation.type"] == "tool"
    tool_input = json.loads(str(dict(second.attributes or {})["langfuse.observation.input"]))
    assert tool_input["api_key"] == REDACTED

    # No secret and no agent note reaches an exported span.
    text = exported_text(spans)
    for secret in PLANTED:
        assert secret not in text, secret
    assert NOTES_TEXT not in text and "agentNotes" not in text
    assert len(spans) == 1 + 6 + 1 + 12 + 2


def test_rows_carry_the_run_trace_id(
    config: FactoryConfig,
    engine: Engine,
    tracing: Tracing,
    no_network: None,
    no_model_calls: None,
) -> None:
    factory = make_factory(config, engine, InMemorySaver(), tracing=tracing)
    run_id = str(uuid.uuid4())
    run_to_end(factory, run_id)
    with Session(engine) as session:
        events = set(session.scalars(select(Event.trace_id)))
    records = {r.trace_id for r in record_rows(engine)}
    assert events == records == {trace_id_hex(run_id)}
    assert len(record_rows(engine)) == 12


def test_resumed_run_stays_in_one_trace_without_repeated_sessions(
    config: FactoryConfig,
    engine: Engine,
    tracing: Tracing,
    exporter: InMemorySpanExporter,
    no_network: None,
    no_model_calls: None,
) -> None:
    """A kill in SMOKE-4's test run; the resume reruns ``build`` but no saved session."""
    factory = make_factory(config, engine, InMemorySaver(), crash_on=4, tracing=tracing)
    run_id = str(uuid.uuid4())
    graph = compile_smoke_graph(factory)
    with pytest.raises(RuntimeError, match="killed"), factory.run_span(run_id):
        graph.invoke(new_run_state(run_id), stage_thread(run_id))
    with factory.run_span(run_id):
        graph.invoke(None, stage_thread(run_id))
    spans = list(exporter.get_finished_spans())

    assert {s.context.trace_id for s in spans if s.context} == {trace_id_for_run(run_id)}
    runs = level(spans, "run")
    assert [span_id(r) for r in runs] == [run_span_id(run_id)] * 2
    assert [r.status.status_code for r in runs] == [StatusCode.ERROR, StatusCode.UNSET]
    builds = [s for s in level(spans, "stage") if s.name == "stage build"]
    assert [b.status.status_code for b in builds] == [StatusCode.ERROR, StatusCode.UNSET]
    sessions = level(spans, "session")
    names = [dict(s.attributes or {})["factory.session"] for s in sessions]
    assert names == expected_record_names(run_id)  # each session once, never repeated
    stories = level(spans, "story")
    assert [parent_id(s) for s in stories] == [span_id(b) for b in builds]


# --- opt-in: the same run in Langfuse -------------------------------------------------------

LANGFUSE_ENV = ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
#: Run, stages, story, sessions (stage 4's two and the tasks' ten), tool calls.
EXPECTED_OBSERVATIONS = 1 + 6 + 1 + 12 + 2


def _observations(host: str, auth: str, trace_id: str) -> list[dict[str, Any]]:
    request = urllib.request.Request(
        f"{host.rstrip('/')}/api/public/v2/observations?traceId={trace_id}"
        "&limit=100&fields=core,basic,metadata,io",
        headers={"Authorization": f"Basic {auth}"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return list(json.load(response)["data"])


@pytest.mark.skipif(
    not all(os.environ.get(name) for name in LANGFUSE_ENV),
    reason="set LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, and LANGFUSE_SECRET_KEY to export",
)
def test_smoke_run_trace_is_visible_in_langfuse(
    config: FactoryConfig, engine: Engine, no_model_calls: None
) -> None:
    host, public, secret = (os.environ[name] for name in LANGFUSE_ENV)
    config = with_secrets(
        config,
        langfuse_host=host,
        langfuse_public_key=public,
        langfuse_secret_key=SecretStr(secret),
    )
    tracing = Tracing.from_config(config)
    assert tracing is not None
    factory = make_factory(
        config, engine, InMemorySaver(), scripts=traced_scripts(), tracing=tracing
    )
    run_id = str(uuid.uuid4())
    try:
        run_to_end(factory, run_id)
    finally:
        tracing.shutdown()  # flushes the batch

    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    trace_id = trace_id_hex(run_id)
    deadline = time.monotonic() + 90
    found: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        found = _observations(host, auth, trace_id)
        if len(found) >= EXPECTED_OBSERVATIONS:
            break
        time.sleep(2)
    assert len(found) == EXPECTED_OBSERVATIONS, [o["name"] for o in found]

    by_level: dict[str, list[dict[str, Any]]] = {}
    for obs in found:
        by_level.setdefault(obs["metadata"]["attributes.factory.level"], []).append(obs)
    (run,) = by_level["run"]
    assert run["parentObservationId"] is None and run["id"] == f"{run_span_id(run_id):016x}"
    assert {o["parentObservationId"] for o in by_level["stage"]} == {run["id"]}
    build = next(o for o in by_level["stage"] if o["name"] == "stage build")
    (story,) = by_level["story"]
    assert story["parentObservationId"] == build["id"]
    assert len(by_level["session"]) == 12
    # Stage 4's story-level sessions sit under the tests stage; the tasks' under the story.
    tests_stage = next(o for o in by_level["stage"] if o["name"] == "stage tests")
    parents = sorted(o["parentObservationId"] for o in by_level["session"])
    assert parents == sorted([tests_stage["id"]] * 2 + [story["id"]] * 10)
    assert {o["type"] for o in by_level["session"]} == {"AGENT"}
    implement = next(
        o
        for o in by_level["session"]
        if o["metadata"]["attributes.factory.session"] == expected_record_names(run_id)[7]
    )
    assert {o["parentObservationId"] for o in by_level["tool_call"]} == {implement["id"]}
    assert {o["type"] for o in by_level["tool_call"]} == {"TOOL"}
    terminal = next(o for o in by_level["tool_call"] if o["name"] == "tool terminal")
    tool_input = terminal["input"]
    if isinstance(tool_input, str):
        tool_input = json.loads(tool_input)
    assert tool_input["api_key"] == REDACTED

    text = json.dumps(found)
    for planted in (*PLANTED, secret):
        assert planted not in text
    assert NOTES_TEXT not in text

    # The rows point at this trace.
    with Session(engine) as session:
        assert set(session.scalars(select(Event.trace_id))) == {trace_id}
    assert {r.trace_id for r in record_rows(engine)} == {trace_id}
    assert {CONVERT, AUDIT} <= {o["metadata"].get("attributes.factory.task") for o in found}
