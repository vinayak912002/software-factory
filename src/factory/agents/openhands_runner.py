"""Real agent sessions on the OpenHands SDK (brief §7.6, §7.16, §7.17; decision 0026).

:class:`OpenHandsAgentRunner` satisfies :class:`~factory.agents.runner.AgentRunner`. For each
session it:

1. caps the spend at what is left of the task budget and the run budget;
2. issues a proxy session key allowed only the session's tier model (§7.17);
3. hands an :class:`ExecutionRequest` to a :class:`SessionExecutor`, whose ``LLM`` uses the
   proxy as ``base_url`` and the session key as ``api_key``;
4. reads the proxy's spend for the key, then revokes the key, on success, failure, and
   timeout alike;
5. prices the session from the SDK's metrics, or from token usage times the tier's
   ``price_per_mtok`` when the SDK did not price every call, and logs a ``cost_mismatch``
   event when that differs from the proxy's spend;
6. writes a ``guard_blocked`` event for each tool call a guard blocked (decision 0032);
7. ends the session ``stopped`` (reason ``context_limit``) once a model call's prompt
   reaches ``limits.context_fraction`` of the model's context window, and writes a
   ``context_limit`` event with the token counts (decision 0039; see
   :class:`ContextGuard`).

Where the agent loop runs is the executor's job. :class:`InProcessExecutor` runs it in the
current process (this is what runs inside the builder container); the orchestrator-side
``factory.agents.container_executor.BuilderContainerExecutor`` starts that container
(decision 0073).

SDK API used (``openhands-sdk`` 1.62.0, confirmed from the installed source; decision 0026):
``LLM(model="litellm_proxy/<model>", base_url, api_key, reasoning_effort, usage_id)``;
``Agent(llm, tools=[Tool(name="FinishTool", params={"response_schema": M})],
include_default_tools=[], mcp_config)``; ``Conversation(agent, workspace,
max_iteration_per_run, max_budget_per_run, hook_config, visualizer=None)``;
``send_message`` then ``run``; ``conversation_stats.get_combined_metrics()``. The context
limit uses ``Conversation(callbacks=[...])``, ``LLM.metrics.token_usages[-1]``
(``prompt_tokens``, ``context_window``), and ``LocalConversation.pause()``
(decision 0048).

Every session's ``finish`` tool carries a response schema (decision 0041): the role's
output under ``output`` (when the role has one) and the agent's handoff notes under
``agentNotes`` (§7.8), built by :func:`finish_schema`. The runner splits the two into
``SessionResult.structured_output`` and ``SessionResult.agent_notes``.

The SDK is imported lazily, so importing :mod:`factory` does not load it. The factory never
reads ``ANTHROPIC_API_KEY``.
"""

from __future__ import annotations

import concurrent.futures
import functools
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, create_model

from factory.agents.guards import GUARD_EVENT_KIND, guard_blocks_from_events
from factory.agents.proxy_keys import ProxyAdminClient, ProxyError, SessionKey
from factory.agents.runner import (
    CONTINUE_STOP_REASONS,
    STOP_CONTEXT_LIMIT,
    STOP_LOOP,
    STOP_MAX_BUDGET,
    STOP_MAX_TURNS,
    STOP_TIMEOUT,
    ModelSpec,
    SessionResult,
    context_limit_tokens,
)
from factory.config import FactoryConfig, Prices
from factory.db.models import CostMethod, Role, SessionStatus, StopCode
from factory.observability.tracing import Scrubber
from factory.records.schema import AgentNotes

if TYPE_CHECKING:
    from openhands.sdk import LLM, Agent, LocalConversation, Tool
    from openhands.sdk.hooks import HookConfig

logger = logging.getLogger(__name__)

#: Role system prompts, one ``<role>.md`` per role (§7.6), added by each role's own task.
PROMPTS_DIR = Path(__file__).parent / "prompts"
#: LiteLLM's provider prefix for a model served by a LiteLLM proxy (decision 0026).
PROXY_MODEL_PREFIX = "litellm_proxy/"
#: ``ConversationErrorEvent.code`` values the SDK emits when a run hits a limit.
LIMIT_ERROR_CODES = frozenset({"MaxIterationsReached", "MaxBudgetReached"})
#: Each limit error code to ``SessionResult.stop_reason`` (decision 0045).
LIMIT_STOP_REASONS: dict[str, str] = {
    "MaxIterationsReached": STOP_MAX_TURNS,
    "MaxBudgetReached": STOP_MAX_BUDGET,
}
#: The name the SDK gives ``FinishTool`` (class name in snake case, minus ``_tool``).
FINISH_TOOL_NAME = "finish"

#: ``(kind, message, data)``; persisted to ``events`` by the caller.
EventSink = Callable[[str, str, dict[str, Any]], None]

#: Event written when the context limit ends a session (decision 0039).
CONTEXT_LIMIT_EVENT = "context_limit"
#: Event written when a session made model calls but the SDK knew no context window,
#: so the context limit could not be checked (decision 0048).
CONTEXT_WINDOW_UNKNOWN_EVENT = "context_window_unknown"
#: Event written when a session ended without ``finish`` and was reminded once (0079).
FINISH_REMINDER_EVENT = "finish_reminder"

#: How often a session that stops without calling ``finish`` is told to call it, in the
#: same conversation, before it counts as failed (decision 0079).
FINISH_REMINDERS = 1
#: The reminder. It names no result: the role's prompt and schema already say what.
FINISH_REMINDER = (
    "You stopped without calling the `finish` tool, so nothing was handed over and this "
    "session counts as failed. Your work so far is kept. Finish any step you still need, "
    "then end by calling `finish` with your result in its required fields (`output` when "
    "your role has one, and `agentNotes`). Do not answer in plain text."
)


def _log_event(kind: str, message: str, data: dict[str, Any]) -> None:
    logger.warning("%s: %s %s", kind, message, data)


class SessionTimeoutError(Exception):
    """An executor stopped a session at its timeout; the runner treats it as one."""


class BudgetExhaustedError(Exception):
    """No budget is left for another session (§7.16)."""

    stop_code = StopCode.LIMIT


class BudgetView(Protocol):
    """What is left to spend; the orchestrator computes it from the ``costs`` table."""

    def task_remaining_usd(self, task_id: str) -> float: ...

    def run_remaining_usd(self) -> float: ...


# --------------------------------------------------------------------------- requests


class LlmSettings(BaseModel):
    """Everything the SDK's ``LLM`` is built from. Only the proxy is ever the ``base_url``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    api_key: SecretStr
    effort: str = Field(min_length=1)
    usage_id: str = Field(min_length=1)


class ExecutionRequest(BaseModel):
    """One session, ready to run."""

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    role: Role
    task_id: str
    instruction: str
    llm: LlmSettings
    max_turns: int = Field(gt=0)
    max_budget_usd: float = Field(gt=0)
    output_schema: type[BaseModel] | None = None
    mcp_config: dict[str, Any] = Field(default_factory=dict)
    #: An ``openhands.sdk.hooks.HookConfig``; ``guards.guard_hook_config()`` in the
    #: builder container (decision 0032).
    hook_config: Any = None
    #: ``limits.context_fraction``: the share of the context window a prompt may reach
    #: before the session is ended (decision 0039).
    context_fraction: float = Field(default=1.0, gt=0, le=1)
    #: The task's bundle on the host; the builder container mounts it (decision 0073).
    bundle_path: Path | None = None


class ExecutionOutcome(BaseModel):
    """What the executor saw; the runner turns it into a :class:`SessionResult`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: SessionStatus
    structured_output: dict[str, Any] | None = None
    #: The agent's ``agentNotes`` from its ``finish`` call, wire names; empty if none.
    agent_notes: dict[str, Any] = Field(default_factory=dict)
    #: Model calls made, and how many of them the SDK priced.
    llm_calls: int = Field(default=0, ge=0)
    priced_calls: int = Field(default=0, ge=0)
    sdk_cost_usd: float = Field(default=0.0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    error_code: str | None = None
    error_detail: str | None = None
    #: Tool calls a guard blocked, as ``guards.guard_blocks_from_events`` reads them.
    guard_blocks: list[dict[str, Any]] = Field(default_factory=list)
    #: Every tool call, as :func:`tool_calls_from_events` reads them (decision 0042).
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    #: True when :class:`ContextGuard` ended the session (it did not finish).
    context_limited: bool = False
    #: True when the SDK's stuck detector ended the session (decision 0121).
    looped: bool = False
    #: Prompt tokens and context window of the last model call (of the call that
    #: reached the limit, when ``context_limited``); ``None`` with no model call.
    context_tokens: int | None = Field(default=None, ge=0)
    context_window: int | None = Field(default=None, ge=0)
    #: Times the session was reminded to call ``finish`` (decision 0079).
    finish_reminders: int = Field(default=0, ge=0)
    #: The session's compressed summary after a context stop (decision 0110).
    context_summary: str | None = None


class SessionExecutor(Protocol):
    """Runs an :class:`ExecutionRequest` somewhere and reports the outcome."""

    #: The proxy address the agent loop reaches; the runner checks it is a configured one.
    proxy_base_url: str

    def bundle_path_for_agent(self, bundle_path: Path) -> str:
        """The bundle's path as the agent sees it."""
        ...

    def execute(self, request: ExecutionRequest) -> ExecutionOutcome: ...


# --------------------------------------------------------------------------- SDK wiring


def sdk_model_name(spec: ModelSpec) -> str:
    """The SDK model string for a tier model served by the proxy."""
    return PROXY_MODEL_PREFIX + spec.model


def build_llm(settings: LlmSettings) -> LLM:
    """The SDK ``LLM``: proxy ``base_url``, session-key ``api_key``, the tier's effort."""
    from openhands.sdk import LLM

    return LLM(
        model=settings.model,
        base_url=settings.base_url,
        api_key=settings.api_key,
        reasoning_effort=settings.effort,
        usage_id=settings.usage_id,
    )


_NOTES_DESCRIPTION = (
    "Your handoff notes for the sessions that come after you: a short summary, the "
    "decisions you made, the interfaces you added or rely on, follow-ups, and open "
    "questions. Name only files you changed and test tags (@AC-xxx) that ran in this "
    "session; anything else makes the record fail its check."
)
_OUTPUT_DESCRIPTION = "Your role's result, in the schema your instructions give."


@functools.cache
def finish_schema(output_schema: type[BaseModel] | None) -> type[BaseModel]:
    """The ``finish`` tool's response schema for a session (decision 0041).

    ``{output: <output_schema>, agentNotes: AgentNotes}``, or ``{agentNotes: AgentNotes}``
    for a role with no output schema (the implementer). Both fields are required; the
    notes' own fields may be empty. Cached, so each role schema gets one class and the
    SDK's per-class schema cache holds.
    """
    fields: dict[str, Any] = {
        "agent_notes": (AgentNotes, Field(alias="agentNotes", description=_NOTES_DESCRIPTION)),
    }
    if output_schema is not None:
        fields["output"] = (output_schema, Field(description=_OUTPUT_DESCRIPTION))
    name = f"{output_schema.__name__}Finish" if output_schema is not None else "NotesFinish"
    model: type[BaseModel] = create_model(
        name,
        __config__=ConfigDict(
            extra="forbid",
            frozen=True,
            validate_by_name=True,
            validate_by_alias=True,
            serialize_by_alias=True,
        ),
        **fields,
    )
    return model


def build_agent(
    llm: LLM,
    output_schema: type[BaseModel] | None,
    mcp_config: Mapping[str, Any] | None = None,
    tools: Sequence[Tool] = (),
) -> Agent:
    """An agent whose ``finish`` tool carries :func:`finish_schema` of ``output_schema``."""
    from openhands.sdk import Agent, Tool

    specs = [
        *tools,
        Tool(name="FinishTool", params={"response_schema": finish_schema(output_schema)}),
    ]
    return Agent(
        llm=llm,
        tools=specs,
        include_default_tools=[],
        mcp_config=dict(mcp_config or {}),
    )


def map_status(
    execution_status: str, error_code: str | None, missing_output: bool
) -> SessionStatus:
    """SDK end state to handoff status: a hit limit or a stuck loop stops, an error fails.

    A loop is ``stopped`` (decision 0121), so it is told apart from an error: it gets one
    fresh retry, then escalates.
    """
    if error_code in LIMIT_ERROR_CODES:
        return SessionStatus.STOPPED
    if execution_status == "finished":
        return SessionStatus.FAILED if missing_output else SessionStatus.DONE
    if execution_status == "stuck":
        return SessionStatus.STOPPED
    if execution_status == "error":
        return SessionStatus.FAILED
    return SessionStatus.STOPPED


def stop_reason(outcome: ExecutionOutcome) -> str | None:
    """``context_limit``, ``loop``, ``max_turns``, or ``max_budget`` for a stopped session.

    The context limit comes first: it fired before the run loop checked the others.
    """
    if outcome.status != SessionStatus.STOPPED:
        return None
    if outcome.context_limited:
        return STOP_CONTEXT_LIMIT
    if outcome.looped:
        return STOP_LOOP
    if outcome.error_code is None:
        return None
    return LIMIT_STOP_REASONS.get(outcome.error_code)


def split_finish(
    raw: Mapping[str, Any] | None, output_schema: type[BaseModel] | None
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """``(structured_output, agent_notes)`` from a ``finish`` response.

    Either part is empty (``None``, ``{}``) when it is missing or does not validate; a
    bad output never discards good notes, and the reverse.
    """
    if raw is None:
        return None, {}
    notes: dict[str, Any] = {}
    if "agentNotes" in raw:
        try:
            notes = AgentNotes.model_validate(raw["agentNotes"]).model_dump(mode="json")
        except ValidationError:
            notes = {}
    output: dict[str, Any] | None = None
    if output_schema is not None and "output" in raw:
        try:
            output = output_schema.model_validate(raw["output"]).model_dump(mode="json")
        except ValidationError:
            output = None
    return output, notes


def finish_called(events: Sequence[Any]) -> bool:
    """Whether the agent called ``finish``. A model can also end a conversation with a
    plain reply; that session never handed over, so it is not ``done`` (§7.8)."""
    from openhands.sdk.event import ActionEvent

    return any(isinstance(e, ActionEvent) and e.tool_name == FINISH_TOOL_NAME for e in events)


def _finish_response(
    conversation: LocalConversation, events: Sequence[Any]
) -> dict[str, Any] | None:
    try:
        finish = conversation.agent.tools_map[FINISH_TOOL_NAME]
        parsed = finish.parse_last_response(events)
    except (RuntimeError, KeyError, ValueError, ValidationError):
        return None
    if parsed is None:
        return None
    if isinstance(parsed, BaseModel):
        return parsed.model_dump(mode="json", by_alias=True)
    return dict(parsed)


#: Longest argument string kept in a tool-call record.
MAX_TOOL_ARGUMENT_CHARS = 500


def _short_arguments(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_TOOL_ARGUMENT_CHARS:
        return f"{value[:MAX_TOOL_ARGUMENT_CHARS]}... [{len(value)} chars]"
    if isinstance(value, dict):
        return {str(k): _short_arguments(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_short_arguments(v) for v in value]
    return value


def _tool_arguments(event: Any) -> dict[str, Any]:
    raw = getattr(getattr(event, "tool_call", None), "arguments", None)
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        action = getattr(event, "action", None)
        parsed = action.model_dump(mode="json", exclude={"kind"}) if action is not None else {}
    return dict(parsed)


def tool_calls_from_events(events: Sequence[Any]) -> list[dict[str, Any]]:
    """One plain-JSON record per tool call, in call order (decision 0042).

    The result of each call is matched by ``tool_call_id``. Argument strings are
    shortened and credential shapes removed. The ``finish`` call's arguments are left
    out, because they hold the agent's free-text notes.
    """
    from openhands.sdk.event import (
        ActionEvent,
        AgentErrorEvent,
        ObservationEvent,
        UserRejectObservation,
    )

    scrubber = Scrubber()
    calls: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for event in events:
        if isinstance(event, ActionEvent):
            arguments = {} if event.tool_name == FINISH_TOOL_NAME else _tool_arguments(event)
            call: dict[str, Any] = {
                "tool": event.tool_name,
                "call_id": event.tool_call_id,
                "arguments": scrubber.value(_short_arguments(arguments)),
                "status": "none",
                "started_at": event.timestamp,
                "ended_at": None,
            }
            calls.append(call)
            by_id[event.tool_call_id] = call
            continue
        if isinstance(event, ObservationEvent):
            status = "error" if getattr(event.observation, "is_error", False) else "ok"
        elif isinstance(event, UserRejectObservation):
            status = "rejected"
        elif isinstance(event, AgentErrorEvent):
            status = "error"
        else:
            continue
        found = by_id.get(event.tool_call_id)
        if found is not None and found["ended_at"] is None:
            found["status"] = status
            found["ended_at"] = event.timestamp
    return calls


class ContextGuard:
    """A conversation callback that ends the session when its prompt grows large.

    After every event it reads the agent LLM's newest per-call token usage. Once a call's
    ``prompt_tokens`` reaches ``fraction`` of that call's ``context_window``, it pauses
    the conversation. The run loop stops after the current step: the step's tool calls
    finish and no further model call is made (probe, decision 0048). It fires once.

    ``prompt_tokens`` is the whole prompt, cache reads and writes included (LiteLLM's
    Anthropic usage mapping). A window of ``0`` means the SDK knew none, and the limit
    is not checked; the runner then writes a ``context_window_unknown`` event.
    """

    def __init__(self, fraction: float) -> None:
        if not 0 < fraction <= 1:
            raise ValueError(f"context fraction must be in (0, 1], got {fraction}")
        self.fraction = fraction
        self.conversation: Any = None
        self.fired = False
        #: The last call's prompt tokens and window; frozen at the call that fired.
        self.prompt_tokens: int | None = None
        self.window: int | None = None
        self._seen = 0

    def attach(self, conversation: Any) -> None:
        """The conversation to read and pause; set before ``run``."""
        self.conversation = conversation

    def __call__(self, _event: Any) -> None:
        if self.fired or self.conversation is None:
            return
        usages = self.conversation.agent.llm.metrics.token_usages
        if len(usages) == self._seen:
            return
        self._seen = len(usages)
        latest = usages[-1]
        self.prompt_tokens, self.window = latest.prompt_tokens, latest.context_window
        if latest.context_window > 0 and latest.prompt_tokens >= context_limit_tokens(
            latest.context_window, self.fraction
        ):
            self.fired = True
            self.conversation.pause()


def outcome_from_conversation(
    conversation: LocalConversation,
    output_schema: type[BaseModel] | None,
    run_error: BaseException | None = None,
    context: ContextGuard | None = None,
) -> ExecutionOutcome:
    """Read status, structured output, cost, and tokens from a finished conversation.

    With ``context`` given, a session the guard paused is ``stopped`` and
    ``context_limited``, unless it finished on that same step (then it is done).
    """
    from openhands.sdk.event.conversation_error import ConversationErrorEvent

    events = list(conversation.state.events)
    last_error = next((e for e in reversed(events) if isinstance(e, ConversationErrorEvent)), None)
    structured, notes = split_finish(_finish_response(conversation, events), output_schema)
    metrics = conversation.conversation_stats.get_combined_metrics()
    usage = metrics.accumulated_token_usage
    error_code = last_error.code if last_error else None
    error_detail = last_error.detail if last_error else None
    if run_error is not None and error_code is None:
        error_code, error_detail = type(run_error).__name__, str(run_error)
    execution_status = str(conversation.state.execution_status.value)
    status = map_status(
        execution_status,
        error_code,
        # Every session ends through ``finish`` (§7.8): a conversation the model ended
        # with a plain reply is failed, even for a role with no output schema.
        missing_output=not finish_called(events)
        or (output_schema is not None and structured is None),
    )
    # A pause on the same step as a hit turn limit ends ``error``; the context stop wins,
    # because a fresh session is what the large prompt needs (decision 0048).
    limited = context is not None and context.fired and execution_status != "finished"
    if limited:
        status = SessionStatus.STOPPED
    return ExecutionOutcome(
        status=status,
        structured_output=structured,
        agent_notes=notes,
        llm_calls=len(metrics.token_usages),
        priced_calls=len(metrics.costs),
        sdk_cost_usd=metrics.accumulated_cost,
        input_tokens=usage.prompt_tokens if usage else 0,
        output_tokens=usage.completion_tokens if usage else 0,
        error_code=error_code,
        error_detail=error_detail,
        looped=execution_status == "stuck" and not limited,
        guard_blocks=guard_blocks_from_events(events),
        tool_calls=tool_calls_from_events(events),
        context_limited=limited,
        context_tokens=context.prompt_tokens if context else None,
        context_window=context.window if context else None,
    )


def run_conversation(
    request: ExecutionRequest,
    workspace: Path,
    tools: Sequence[Tool] = (),
    llm_factory: Callable[[LlmSettings], LLM] = build_llm,
) -> ExecutionOutcome:
    """Run one session in this process, with ``workspace`` as the agent's working directory.

    ``llm_factory`` is a test seam: an SDK ``TestLLM`` in place of the proxy (decision 0073).
    """
    agent = build_agent(llm_factory(request.llm), request.output_schema, request.mcp_config, tools)
    return run_agent(request, agent, workspace)


def run_agent(request: ExecutionRequest, agent: Agent, workspace: Path) -> ExecutionOutcome:
    """Run ``agent`` on ``request``'s instruction, with the context limit (decision 0039).

    No condenser is set on the agent (the SDK's default is none), so the context is
    never cut silently; a large one ends the session instead.
    """
    from openhands.sdk import Conversation
    from openhands.sdk.conversation.exceptions import ConversationRunError

    if agent.condenser is not None:
        raise ValueError("agents must run without a condenser (decision 0039)")
    hook_config: HookConfig | None = request.hook_config
    guard = ContextGuard(request.context_fraction)
    conversation = Conversation(
        agent=agent,
        workspace=str(workspace),
        max_iteration_per_run=request.max_turns,
        max_budget_per_run=request.max_budget_usd,
        hook_config=hook_config,
        callbacks=[guard],
        visualizer=None,
    )
    guard.attach(conversation)
    # The SDK's ``@observe`` decorator erases these two methods' types (P is inferred as
    # Never when no formatter is passed), so call them untyped.
    runnable: Any = conversation
    run_error: BaseException | None = None
    reminders = 0
    try:
        runnable.send_message(request.instruction)
        runnable.run()
        # A model may end with a plain reply instead of ``finish``: remind it, in the same
        # conversation, so its work is not lost (decision 0079). Not after an error, a
        # limit, or a context stop: those end the session as they are.
        while (
            reminders < FINISH_REMINDERS
            and not guard.fired
            and str(conversation.state.execution_status.value) == "finished"
            and not finish_called(list(conversation.state.events))
        ):
            reminders += 1
            runnable.send_message(FINISH_REMINDER)
            runnable.run()
    except ConversationRunError as error:
        run_error = error
    try:
        # Decision 0110: a session the context limit ended writes its own compressed
        # summary first, so its cost is in the metrics read below; so does one that hit
        # its turn limit, which a fresh session also carries on (decision 0121).
        ends_short = guard.fired or hit_turn_limit(conversation)
        summary = summarize_context(conversation, agent) if ends_short else None
        outcome = outcome_from_conversation(conversation, request.output_schema, run_error, guard)
        return outcome.model_copy(
            update={"finish_reminders": reminders, "context_summary": summary}
        )
    finally:
        conversation.close()


#: The request for the summary a context-stopped session hands on (decision 0110).
CONTEXT_SUMMARY_REQUEST = (
    "STOP. Your context or turn limit is reached and this session ends now; a fresh session of "
    "the same role carries on with your task. Do not call any tool. Reply with plain text "
    "only: a compressed summary for that session, at most 300 words, in these parts:\n"
    "1. Read: each file, spec rule, or section you already read, and the one fact from it "
    "that matters (no quotes longer than one line).\n"
    "2. Found: your conclusions so far, with the spec IDs or files they rest on.\n"
    "3. Left: what is still to check or do, in order.\n"
    "4. Avoid: calls that cost much context or failed (for example a whole document "
    "section or a search outside /workspace), so the next session does not repeat them."
)
#: The longest summary kept; a longer reply is cut (decision 0110).
CONTEXT_SUMMARY_MAX_CHARS = 4000
#: Each message's text in the summary call's transcript is cut to this (decision 0110).
TRANSCRIPT_PART_MAX_CHARS = 3000


def session_transcript(messages: Sequence[Any]) -> str:
    """The session's messages as one plain-text transcript, each part cut short.

    Plain text, so the summary call carries no tool calls and no signed thinking blocks,
    which the provider refuses outside the session's own calls (decision 0110).
    """
    from openhands.sdk.llm import TextContent

    lines: list[str] = []
    for message in messages:
        text = "\n".join(p.text for p in message.content if isinstance(p, TextContent)).strip()
        if len(text) > TRANSCRIPT_PART_MAX_CHARS:
            cut = len(text) - TRANSCRIPT_PART_MAX_CHARS
            text = f"{text[:TRANSCRIPT_PART_MAX_CHARS]}\n[... {cut} more characters]"
        label = message.role if message.role != "tool" else f"tool result ({message.name})"
        if text:
            lines.append(f"## {label}\n{text}")
        for call in message.tool_calls or []:
            arguments = str(call.arguments)[:500]
            lines.append(f"## {message.role} calls {call.name}\n{arguments}")
    return "\n\n".join(lines)


def hit_turn_limit(conversation: Any) -> bool:
    """Whether the run ended on the SDK's ``MaxIterationsReached`` (decision 0121)."""
    from openhands.sdk.event.conversation_error import ConversationErrorEvent

    events = list(conversation.state.events)
    last = next((e for e in reversed(events) if isinstance(e, ConversationErrorEvent)), None)
    return last is not None and last.code == "MaxIterationsReached"


def summarize_context(conversation: Any, agent: Agent) -> str | None:
    """The session's compressed summary of its own work, by one model call with no tools.

    The call gets the session as a plain-text transcript (:func:`session_transcript`)
    plus :data:`CONTEXT_SUMMARY_REQUEST` in one user message; the session's window still
    has room, since the context guard stops at a fraction of it and long parts are cut.
    ``None`` when the call fails or gives no text: the fresh session then starts from
    the handoff record alone (decision 0110).
    """
    from openhands.sdk.event.base import LLMConvertibleEvent
    from openhands.sdk.llm import Message, TextContent

    try:
        events = [e for e in conversation.state.events if isinstance(e, LLMConvertibleEvent)]
        transcript = session_transcript(LLMConvertibleEvent.events_to_messages(events))
        prompt = f"Your session so far:\n\n{transcript}\n\n---\n\n{CONTEXT_SUMMARY_REQUEST}"
        # The conversation's own agent: the one passed in may be an uninitialized copy,
        # as it was in the builder container. Its LLM, so the cost is the session's.
        live = getattr(conversation, "agent", None) or agent
        response = live.llm.completion([Message(role="user", content=[TextContent(text=prompt)])])
        parts = response.message.content or []
        text = "\n".join(p.text for p in parts if isinstance(p, TextContent)).strip()
    except Exception as error:  # the summary is a help, never a reason to fail the session
        # The session log (stderr) says why, since nothing else does.
        logger.warning("context summary failed: %s: %s", type(error).__name__, error)
        return None
    if not text:
        logger.warning("context summary: the reply had no text")
    return text[:CONTEXT_SUMMARY_MAX_CHARS] or None


class InProcessExecutor:
    """Runs the agent loop in this process. Used inside the builder container (decision 0026).

    Agent tools act on ``workspace``, so never point this at a host directory without the
    builder container's isolation and guards.
    """

    def __init__(
        self,
        proxy_base_url: str,
        workspace: Path,
        tools_for_role: Callable[[Role], Sequence[Tool]] | None = None,
        llm_factory: Callable[[LlmSettings], LLM] = build_llm,
    ) -> None:
        self.proxy_base_url = proxy_base_url
        self.workspace = workspace
        self._tools_for_role = tools_for_role
        self._llm_factory = llm_factory

    def bundle_path_for_agent(self, bundle_path: Path) -> str:
        return str(bundle_path)

    def execute(self, request: ExecutionRequest) -> ExecutionOutcome:
        tools = self._tools_for_role(request.role) if self._tools_for_role else ()
        return run_conversation(request, self.workspace, tools, self._llm_factory)


# --------------------------------------------------------------------------- cost


def computed_cost(input_tokens: int, output_tokens: int, prices: Prices) -> float:
    """Token usage times the tier's prices (USD per million tokens)."""
    return (input_tokens * prices.input + output_tokens * prices.output) / 1_000_000


def session_cost(outcome: ExecutionOutcome, prices: Prices) -> tuple[float, CostMethod]:
    """The SDK's cost when it priced every call; otherwise computed from tokens (§7.11)."""
    if outcome.priced_calls >= outcome.llm_calls:
        return outcome.sdk_cost_usd, CostMethod.SDK
    return computed_cost(outcome.input_tokens, outcome.output_tokens, prices), CostMethod.COMPUTED


def costs_match(
    factory_cost: float, proxy_cost: float, abs_tolerance: float, rel_tolerance: float
) -> bool:
    """True when the two numbers differ by no more than the larger tolerance."""
    allowed = max(abs_tolerance, rel_tolerance * max(factory_cost, proxy_cost))
    return abs(factory_cost - proxy_cost) <= allowed


# --------------------------------------------------------------------------- runner


class OpenHandsAgentRunner:
    """:class:`~factory.agents.runner.AgentRunner` backed by the OpenHands SDK and the proxy."""

    def __init__(
        self,
        config: FactoryConfig,
        run_id: str,
        proxy: ProxyAdminClient,
        executor: SessionExecutor,
        budget: BudgetView,
        *,
        on_event: EventSink | None = None,
        prompts_dir: Path = PROMPTS_DIR,
        mcp_config: Mapping[str, Any] | None = None,
        hook_config: HookConfig | None = None,
        timeout_seconds: float | None = None,
        cost_abs_tolerance_usd: float = 1e-6,
        cost_rel_tolerance: float = 0.01,
    ) -> None:
        allowed = {
            config.env.llm_proxy_url.rstrip("/"),
            config.llm_proxy.url_for_containers.rstrip("/"),
        }
        if executor.proxy_base_url.rstrip("/") not in allowed:
            raise ValueError(
                f"executor proxy URL {executor.proxy_base_url!r} is not a configured "
                "LLM proxy address (LLM_PROXY_URL or llm_proxy.url_for_containers)"
            )
        self.config = config
        self.run_id = run_id
        self.proxy = proxy
        self.executor = executor
        self.budget = budget
        self._on_event = on_event or _log_event
        self.prompts_dir = prompts_dir
        self.mcp_config = dict(mcp_config or {})
        self.hook_config = hook_config
        ttl_minutes = config.llm_proxy.session_key_ttl_minutes
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else ttl_minutes * 60
        self._abs_tol = cost_abs_tolerance_usd
        self._rel_tol = cost_rel_tolerance
        self._attempts: dict[tuple[str, Role], int] = {}

    # --- helpers ----------------------------------------------------------------------

    def _instruction(self, role: Role, task_id: str, bundle_path: Path) -> str:
        prompt_file = self.prompts_dir / f"{role.value}.md"
        if not prompt_file.is_file():
            raise NotImplementedError(
                f"no system prompt for role {role.value!r} at {prompt_file}; "
                "each role's prompt is added by that role's own task (brief §7.6)"
            )
        prompt = prompt_file.read_text(encoding="utf-8")
        bundle = self.executor.bundle_path_for_agent(bundle_path)
        return f"{prompt.rstrip()}\n\nTask: {task_id}\nContext bundle: {bundle}\n"

    def _session_budget(self, task_id: str) -> float:
        budget = min(self.budget.task_remaining_usd(task_id), self.budget.run_remaining_usd())
        if budget <= 0:
            raise BudgetExhaustedError(f"no budget left for a session on task {task_id}")
        return budget

    def _execute_with_timeout(self, request: ExecutionRequest) -> ExecutionOutcome | None:
        """The outcome, or ``None`` on timeout (the runner's or the executor's own).

        Revoking the key then stops the agent's calls.
        """
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(self.executor.execute, request)
        try:
            return future.result(timeout=self.timeout_seconds)
        except (concurrent.futures.TimeoutError, SessionTimeoutError):
            return None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _revoke_failed(self, key: SessionKey, error: ProxyError) -> None:
        self._on_event(
            "session_key_revoke_failed",
            f"could not revoke session key {key.alias}; it expires after {key.ttl_minutes} min",
            {"session": key.alias, "error": str(error)},
        )

    def _proxy_spend(self, key: SessionKey) -> float | None:
        try:
            return self.proxy.key_spend(key)
        except ProxyError as error:
            self._on_event(
                "proxy_spend_unavailable",
                f"could not read proxy spend for {key.alias}",
                {"session": key.alias, "error": str(error)},
            )
            return None

    # --- AgentRunner ------------------------------------------------------------------

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        attempt = self._attempts.get((task_id, role), 0) + 1
        self._attempts[(task_id, role)] = attempt
        session = f"factory/{self.run_id}/{task_id}/{role.value}/{attempt}"
        budget = self._session_budget(task_id)
        instruction = self._instruction(role, task_id, context_bundle_path)

        with self.proxy.session_key(
            session,
            budget_usd=budget,
            models=[model.model],
            ttl_minutes=self.config.llm_proxy.session_key_ttl_minutes,
            metadata={"run_id": self.run_id, "task_id": task_id, "role": role.value},
            on_revoke_error=self._revoke_failed,
        ) as key:
            request = ExecutionRequest(
                role=role,
                task_id=task_id,
                instruction=instruction,
                llm=LlmSettings(
                    model=sdk_model_name(model),
                    base_url=self.executor.proxy_base_url,
                    api_key=key.key,
                    effort=model.effort,
                    usage_id=session,
                ),
                max_turns=model.max_turns,
                max_budget_usd=budget,
                output_schema=output_schema,
                mcp_config=self.mcp_config,
                hook_config=self.hook_config,
                context_fraction=self.config.limits.context_fraction,
                bundle_path=context_bundle_path,
            )
            outcome = self._execute_with_timeout(request)
            proxy_cost = self._proxy_spend(key)

        if outcome is None:
            self._on_event(
                "session_timeout",
                f"session {session} ran past {self.timeout_seconds:.0f}s; key revoked",
                {"session": session, "timeout_seconds": self.timeout_seconds},
            )
            # The SDK's metrics are out of reach, so the proxy's spend is the best number.
            return SessionResult(
                status=SessionStatus.STOPPED,
                cost_usd=proxy_cost or 0.0,
                cost_method=CostMethod.COMPUTED,
                proxy_cost_usd=proxy_cost,
                model=model.model,
                stop_reason=STOP_TIMEOUT,
            )

        for block in outcome.guard_blocks:
            self._on_event(
                GUARD_EVENT_KIND,
                str(block.get("reason", "blocked")),
                {**block, "session": session, "role": role.value, "task": task_id},
            )
        self._context_events(session, role, task_id, outcome)
        if outcome.finish_reminders:
            self._on_event(
                FINISH_REMINDER_EVENT,
                f"session {session} stopped without finish and was reminded "
                f"{outcome.finish_reminders} time(s); it ended {outcome.status.value}",
                {
                    "session": session,
                    "role": role.value,
                    "task": task_id,
                    "reminders": outcome.finish_reminders,
                    "status": outcome.status.value,
                },
            )
        cost, method = session_cost(outcome, model.price_per_mtok)
        if proxy_cost is not None and not costs_match(
            cost, proxy_cost, self._abs_tol, self._rel_tol
        ):
            self._on_event(
                "cost_mismatch",
                f"session {session}: factory cost {cost:.6f} USD, proxy spend {proxy_cost:.6f} USD",
                {
                    "session": session,
                    "factory_cost_usd": cost,
                    "cost_method": method.value,
                    "proxy_cost_usd": proxy_cost,
                },
            )
        return SessionResult(
            status=outcome.status,
            cost_usd=cost,
            cost_method=method,
            proxy_cost_usd=proxy_cost,
            input_tokens=outcome.input_tokens,
            output_tokens=outcome.output_tokens,
            model=model.model,
            structured_output=outcome.structured_output,
            agent_notes=outcome.agent_notes,
            tool_calls=outcome.tool_calls,
            guard_blocks=outcome.guard_blocks,
            stop_reason=stop_reason(outcome),
            context_tokens=outcome.context_tokens,
            context_window=outcome.context_window,
            context_summary=(
                outcome.context_summary if stop_reason(outcome) in CONTINUE_STOP_REASONS else None
            ),
        )

    def _context_events(
        self, session: str, role: Role, task_id: str, outcome: ExecutionOutcome
    ) -> None:
        """``context_limit`` with the token counts, or ``context_window_unknown``."""
        fraction = self.config.limits.context_fraction
        data: dict[str, Any] = {
            "session": session,
            "role": role.value,
            "task": task_id,
            "prompt_tokens": outcome.context_tokens,
            "context_window": outcome.context_window,
            "context_fraction": fraction,
        }
        if outcome.context_limited and outcome.context_window:
            limit = context_limit_tokens(outcome.context_window, fraction)
            self._on_event(
                CONTEXT_LIMIT_EVENT,
                f"session {session} ended: prompt {outcome.context_tokens} tokens reached "
                f"{limit} ({fraction:g} of a {outcome.context_window}-token window)",
                {**data, "limit_tokens": limit},
            )
        elif outcome.llm_calls > 0 and not outcome.context_window:
            self._on_event(
                CONTEXT_WINDOW_UNKNOWN_EVENT,
                f"session {session}: the SDK reported no context window; "
                "the context limit was not checked",
                data,
            )
