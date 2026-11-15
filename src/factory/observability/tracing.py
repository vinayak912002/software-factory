"""OpenTelemetry tracing, exported to Langfuse over OTLP (brief §7.11; decision 0042).

Span levels: run, then stage, then story, then agent session, then tool call.

* **One trace per run.** A run's trace ID is its run UUID as 128 bits, so every span of
  the run lands in one trace, also after a resume in a new process, and the trace is
  found from the run ID alone (:func:`trace_id_hex`). The run span's own span ID is
  derived from the run ID too (:func:`run_span_id`), so a stage span always names the
  run span as its parent, even when the run span is not open in this process.
* **Stage** spans come from :func:`traced_stage_nodes`, which wraps each stage node.
  **Story** spans are opened by the stage that works on a story (:meth:`Tracing.story`).
  **Session** spans wrap one ``run_session`` call (:meth:`Tracing.session`), and each
  tool call the session reports (``SessionResult.tool_calls``) becomes a child span
  with the times the SDK recorded.
* **Secrets never leave.** Every attribute passes the :class:`Scrubber` when it is set,
  and the exporter (:class:`ScrubbingSpanExporter`) scrubs every span, its events, and
  its status again just before export. An attribute whose name is a secret word
  (``password``, ``token``, ``secret``, ``key``, ...) is replaced, and so is every
  configured secret value and anything shaped like a credential inside a string.
  Agent notes are free text from a model, so they are never put on a span.

Langfuse reads OTLP at ``<LANGFUSE_HOST>/api/public/otel/v1/traces`` with Basic auth of
the project's public and secret key (:meth:`Tracing.from_config`).
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import logging
import random
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.id_generator import IdGenerator
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    Status,
    StatusCode,
    TraceFlags,
)

if TYPE_CHECKING:
    from factory.agents.runner import SessionResult
    from factory.config import FactoryConfig
    from factory.graph.nodes import Node
    from factory.graph.state import RunState, Stage

logger = logging.getLogger(__name__)

#: Langfuse's OTLP traces endpoint, below ``LANGFUSE_HOST``.
LANGFUSE_TRACES_PATH = "/api/public/otel/v1/traces"
REDACTED = "[REDACTED]"
TRACER_NAME = "factory"
#: Longest string kept in an attribute; longer ones are cut, so a file body stays out.
MAX_ATTRIBUTE_CHARS = 2000

#: An attribute or argument whose name has one of these as a word is replaced whole.
SECRET_WORDS: tuple[str, ...] = (
    "password",
    "passwd",
    "token",
    "secret",
    "key",
    "apikey",
    "credential",
    "credentials",
    "authorization",
    "cookie",
    "dsn",
)

#: Credential shapes replaced inside any string. The ``name=value`` form keeps the name.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), rf"\1 {REDACTED}"),
    (re.compile(r"\b(?:sk|pk|rk)-(?:lf-|ant-|proj-)?[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), REDACTED),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"), REDACTED),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), REDACTED),
    (re.compile(r"(?i)(://[^/\s:@]+):[^/\s@]+@"), rf"\1:{REDACTED}@"),
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_.-]*(?:password|passwd|token|secret|api[_-]?key|"
            r"access[_-]?key|private[_-]?key)[A-Za-z0-9_.-]*)(\s*[=:]\s*)"
            r"(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)"
        ),
        rf"\1\2{REDACTED}",
    ),
)

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")


def _words(name: str) -> list[str]:
    return [w.lower() for w in _SPLIT.split(_CAMEL.sub("_", name)) if w]


class Scrubber:
    """Removes secrets from span attributes and tool arguments.

    ``secrets`` are exact values to replace wherever they appear (values shorter than 8
    characters are ignored, so a short word is never blanked across every span).
    """

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        values = {s for s in secrets if s and len(s) >= 8}
        self._secrets = sorted(values, key=len, reverse=True)

    @classmethod
    def from_config(cls, config: FactoryConfig) -> Scrubber:
        """A scrubber that knows every secret value in the factory's environment."""
        env = config.env
        found: list[str] = []
        for name in type(env).model_fields:
            value = getattr(env, name)
            if value is not None and hasattr(value, "get_secret_value"):
                found.append(value.get_secret_value())
        return cls(found)

    def with_secrets(self, *secrets: str) -> Scrubber:
        """A scrubber that also replaces ``secrets``."""
        return Scrubber([*self._secrets, *secrets])

    @staticmethod
    def is_secret_name(name: str) -> bool:
        """True when a word of ``name`` is, or ends in, a secret word (``apiKey``, ``db_password``).

        ``input_tokens`` is not secret: ``tokens`` is a different word from ``token``.
        """
        return any(w == s or w.endswith(s) for w in _words(name) for s in SECRET_WORDS)

    def text(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, REDACTED)
        for pattern, replacement in _SECRET_PATTERNS:
            value = pattern.sub(replacement, value)
        if len(value) > MAX_ATTRIBUTE_CHARS:
            value = f"{value[:MAX_ATTRIBUTE_CHARS]}... [{len(value)} chars]"
        return value

    def value(self, value: Any) -> Any:
        """``value`` with secrets removed; mappings and sequences are walked."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, bytes):
            return self.text(value.decode("utf-8", errors="replace"))
        if isinstance(value, Mapping):
            return {
                str(k): REDACTED if self.is_secret_name(str(k)) else self.value(v)
                for k, v in value.items()
            }
        if isinstance(value, list | tuple):
            return [self.value(v) for v in value]
        return value

    def attributes(self, attributes: Mapping[str, Any] | None) -> dict[str, Any]:
        """Span attributes with secrets removed. Names keep their place; values go."""
        out: dict[str, Any] = {}
        for name, value in (attributes or {}).items():
            if self.is_secret_name(name):
                out[name] = REDACTED
            elif isinstance(value, list | tuple):
                out[name] = tuple(self.value(v) for v in value)
            else:
                out[name] = self.value(value)
        return out

    def span(self, span: ReadableSpan) -> ReadableSpan:
        """A copy of ``span`` with its attributes, events, and status scrubbed."""
        events = [
            Event(e.name, self.attributes(e.attributes), timestamp=e.timestamp) for e in span.events
        ]
        status = span.status
        if status.description:
            status = Status(status.status_code, self.text(status.description))
        return ReadableSpan(
            name=self.text(span.name),
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=self.attributes(span.attributes),
            events=events,
            links=span.links,
            kind=span.kind,
            status=status,
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )


class ScrubbingSpanExporter(SpanExporter):
    """Scrubs every span just before handing it to ``inner``."""

    def __init__(self, inner: SpanExporter, scrubber: Scrubber) -> None:
        self.inner = inner
        self.scrubber = scrubber

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self.inner.export([self.scrubber.span(s) for s in spans])

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.inner.force_flush(timeout_millis)


# --------------------------------------------------------------------------- IDs


def trace_id_for_run(run_id: str | uuid.UUID) -> int:
    """The run's trace ID: its UUID as a 128-bit number (never 0 for a real UUID)."""
    value = uuid.UUID(str(run_id)).int
    if value == 0:
        raise ValueError("the nil UUID cannot be a trace ID")
    return value


def trace_id_hex(run_id: str | uuid.UUID) -> str:
    """The run's trace ID as Langfuse and the ``trace_id`` columns show it: 32 hex digits."""
    return f"{trace_id_for_run(run_id):032x}"


def run_span_id(run_id: str | uuid.UUID) -> int:
    """The run span's span ID, derived from the run ID so every process agrees on it."""
    digest = hashlib.sha256(f"factory-run:{uuid.UUID(str(run_id))}".encode()).digest()
    return int.from_bytes(digest[:8], "big") or 1


_FORCED_IDS: contextvars.ContextVar[tuple[int, int] | None] = contextvars.ContextVar(
    "factory_forced_span_ids", default=None
)


class _RunIdGenerator(IdGenerator):
    """Random IDs, except while :meth:`Tracing.run` starts the run span."""

    def generate_span_id(self) -> int:
        forced = _FORCED_IDS.get()
        if forced is not None:
            return forced[1]
        return random.getrandbits(64) or 1

    def generate_trace_id(self) -> int:
        forced = _FORCED_IDS.get()
        if forced is not None:
            return forced[0]
        return random.getrandbits(128) or 1


def _run_parent(run_id: str) -> otel_context.Context:
    """A context whose parent is the run span, whether or not it is open here."""
    parent = SpanContext(
        trace_id=trace_id_for_run(run_id),
        span_id=run_span_id(run_id),
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    return trace.set_span_in_context(NonRecordingSpan(parent))


def _parent_in_run(run_id: str) -> otel_context.Context:
    """The current span when it belongs to the run's trace, else the run span."""
    current = trace.get_current_span().get_span_context()
    if current.is_valid and current.trace_id == trace_id_for_run(run_id):
        return otel_context.get_current()
    return _run_parent(run_id)


def _nanos(timestamp: str | None) -> int | None:
    """An ISO time (the SDK writes local time without a zone) as Unix nanoseconds."""
    if not timestamp:
        return None
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return int(parsed.timestamp() * 1_000_000_000)


# --------------------------------------------------------------------------- tracing


class Tracing:
    """The factory's tracer: its own provider (the global one is left alone)."""

    def __init__(
        self,
        exporter: SpanExporter,
        *,
        scrubber: Scrubber | None = None,
        batch: bool = True,
        service_name: str = "software-factory",
    ) -> None:
        self.scrubber = scrubber or Scrubber()
        self.provider = TracerProvider(
            resource=Resource.create({"service.name": service_name}),
            id_generator=_RunIdGenerator(),
            shutdown_on_exit=False,
        )
        wrapped = ScrubbingSpanExporter(exporter, self.scrubber)
        processor = BatchSpanProcessor(wrapped) if batch else SimpleSpanProcessor(wrapped)
        self.provider.add_span_processor(processor)
        self.tracer = self.provider.get_tracer(TRACER_NAME)

    @classmethod
    def langfuse(
        cls,
        host: str,
        public_key: str,
        secret_key: str,
        *,
        scrubber: Scrubber | None = None,
        batch: bool = True,
    ) -> Tracing:
        """Export to Langfuse at ``host`` with the project's keys."""
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
        exporter = OTLPSpanExporter(
            endpoint=host.rstrip("/") + LANGFUSE_TRACES_PATH,
            headers={"Authorization": f"Basic {auth}"},
            timeout=10,
        )
        known = (scrubber or Scrubber()).with_secrets(public_key, secret_key)
        return cls(exporter, scrubber=known, batch=batch)

    @classmethod
    def from_config(cls, config: FactoryConfig, *, batch: bool = True) -> Tracing | None:
        """Langfuse tracing when ``LANGFUSE_HOST`` and both keys are set, else ``None``."""
        env = config.env
        if not (env.langfuse_host and env.langfuse_public_key and env.langfuse_secret_key):
            return None
        return cls.langfuse(
            env.langfuse_host,
            env.langfuse_public_key,
            env.langfuse_secret_key.get_secret_value(),
            scrubber=Scrubber.from_config(config),
            batch=batch,
        )

    # --- span helpers ---------------------------------------------------------------

    def set(self, span: Span, attributes: Mapping[str, Any]) -> None:
        """Set scrubbed attributes; ``None`` values are skipped, dicts become JSON."""
        plain: dict[str, Any] = {}
        for name, value in attributes.items():
            if value is None:
                continue
            if isinstance(value, Mapping):
                value = json.dumps(self.scrubber.value(value), ensure_ascii=False, default=str)
            elif isinstance(value, list | tuple):
                value = [str(v) for v in value]
            plain[name] = value
        span.set_attributes(self.scrubber.attributes(plain))

    @contextmanager
    def _span(
        self,
        name: str,
        parent: otel_context.Context,
        attributes: Mapping[str, Any],
        start_time: int | None = None,
    ) -> Iterator[Span]:
        with self.tracer.start_as_current_span(
            self.scrubber.text(name),
            context=parent,
            start_time=start_time,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            self.set(span, attributes)
            try:
                yield span
            except BaseException as error:
                span.set_status(Status(StatusCode.ERROR, self.scrubber.text(type(error).__name__)))
                raise

    # --- the levels -----------------------------------------------------------------

    @contextmanager
    def run(self, run_id: str, **attributes: Any) -> Iterator[Span]:
        """The run span: the trace's root, with IDs fixed by the run ID.

        Open it around one drive of the run graph. A resumed run opens it again with the
        same IDs, and Langfuse keeps one run observation.
        """
        token = _FORCED_IDS.set((trace_id_for_run(run_id), run_span_id(run_id)))
        try:
            span = self.tracer.start_span("factory run", context=otel_context.Context())
        finally:
            _FORCED_IDS.reset(token)
        self.set(
            span,
            {
                "langfuse.trace.name": "factory run",
                "langfuse.observation.type": "span",
                "factory.level": "run",
                "factory.run_id": run_id,
                **attributes,
            },
        )
        with trace.use_span(
            span, end_on_exit=True, record_exception=False, set_status_on_exception=False
        ):
            try:
                yield span
            except BaseException as error:
                span.set_status(Status(StatusCode.ERROR, self.scrubber.text(type(error).__name__)))
                raise

    @contextmanager
    def stage(self, run_id: str, stage: str) -> Iterator[Span]:
        """One stage node's span, always a child of the run span."""
        with self._span(
            f"stage {stage}",
            _run_parent(run_id),
            {
                "langfuse.observation.type": "span",
                "factory.level": "stage",
                "factory.run_id": run_id,
                "factory.stage": stage,
            },
        ) as span:
            yield span

    @contextmanager
    def story(self, run_id: str, story: str, **attributes: Any) -> Iterator[Span]:
        """One story's span, inside the current stage span (else under the run)."""
        with self._span(
            f"story {story}",
            _parent_in_run(run_id),
            {
                "langfuse.observation.type": "span",
                "factory.level": "story",
                "factory.run_id": run_id,
                "factory.story": story,
                **attributes,
            },
        ) as span:
            yield span

    @contextmanager
    def session(
        self,
        run_id: str,
        session: str,
        *,
        role: str,
        task: str | None,
        story: str,
        attempt: int,
        model: str,
        tier: str,
        step: str | None = None,
    ) -> Iterator[Span]:
        """One agent session's span, inside the current story span (else under the run).

        Call :meth:`end_session` with the result before leaving the block.
        """
        with self._span(
            f"session {role} {task or story} #{attempt}",
            _parent_in_run(run_id),
            {
                "langfuse.observation.type": "agent",
                "factory.level": "session",
                "factory.run_id": run_id,
                "factory.session": session,
                "factory.role": role,
                "factory.story": story,
                "factory.task": task,
                "factory.step": step,
                "factory.attempt": attempt,
                "factory.model_tier": tier,
                "gen_ai.request.model": model,
            },
        ) as span:
            yield span

    def end_session(self, span: Span, result: SessionResult) -> None:
        """Put the session's result on its span and add one child span per tool call.

        Only tool output goes on the span: status, cost, tokens, files, and checks. The
        agent's notes are free text and stay off it.
        """
        self.set(
            span,
            {
                "factory.status": result.status.value,
                "factory.cost_usd": result.cost_usd,
                "factory.cost_method": result.cost_method.value,
                "factory.proxy_cost_usd": result.proxy_cost_usd,
                "gen_ai.response.model": result.model,
                "gen_ai.usage.input_tokens": result.input_tokens,
                "gen_ai.usage.output_tokens": result.output_tokens,
                "factory.files_changed": result.files_changed,
                "factory.checks": result.checks or None,
                "factory.tool_calls": len(result.tool_calls),
            },
        )
        if result.status.value != "done":
            span.set_status(Status(StatusCode.ERROR, f"session ended {result.status.value}"))
        self.tool_calls(span, result.tool_calls)

    def tool_calls(self, parent: Span, calls: Sequence[Mapping[str, Any]]) -> None:
        """One span per tool call, a child of ``parent``, at the times it ran."""
        context = trace.set_span_in_context(parent)
        for call in calls:
            name = str(call.get("tool") or "tool")
            span = self.tracer.start_span(
                self.scrubber.text(f"tool {name}"),
                context=context,
                start_time=_nanos(call.get("started_at")),
            )
            self.set(
                span,
                {
                    "langfuse.observation.type": "tool",
                    "factory.level": "tool_call",
                    "factory.tool": name,
                    "factory.tool_call_id": call.get("call_id"),
                    "factory.tool_status": call.get("status"),
                    "langfuse.observation.input": dict(call.get("arguments") or {}),
                },
            )
            if call.get("status") in {"error", "rejected"}:
                span.set_status(Status(StatusCode.ERROR, f"tool call {call.get('status')}"))
            span.end(end_time=_nanos(call.get("ended_at")))

    # --- lifecycle ------------------------------------------------------------------

    def flush(self, timeout_millis: int = 30000) -> bool:
        return self.provider.force_flush(timeout_millis)

    def shutdown(self) -> None:
        self.provider.shutdown()


def traced_stage_nodes(nodes: Mapping[Stage, Node], tracing: Tracing | None) -> dict[Stage, Node]:
    """``nodes`` with each wrapped in its stage span; unchanged when ``tracing`` is ``None``."""
    if tracing is None:
        return dict(nodes)
    return {stage: _traced(stage, node, tracing) for stage, node in nodes.items()}


def _traced(stage: Stage, node: Node, tracing: Tracing) -> Node:
    def traced(state: RunState) -> Any:
        with tracing.stage(state["run_id"], stage):
            return node(state)

    traced.__name__ = node.__name__
    traced.__qualname__ = getattr(node, "__qualname__", node.__name__)
    traced.__doc__ = node.__doc__
    return traced


__all__ = [
    "LANGFUSE_TRACES_PATH",
    "REDACTED",
    "SECRET_WORDS",
    "Scrubber",
    "ScrubbingSpanExporter",
    "Tracing",
    "run_span_id",
    "trace_id_for_run",
    "trace_id_hex",
    "traced_stage_nodes",
]
