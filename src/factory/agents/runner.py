"""The agent runner interface (brief §7.6, §7.16, §11).

One interface, two implementations: ``OpenHandsAgentRunner`` (real model sessions,
E1-S2-T2) and :class:`~factory.agents.fake_runner.FakeAgentRunner` (scripted results, so
graph logic is tested with no model calls). Graph code depends only on
:class:`AgentRunner`, :class:`ModelSpec`, and :class:`SessionResult`.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from factory.config import FactoryConfig, Prices
from factory.db.models import CostMethod, Role, SessionStatus


class ModelSpec(BaseModel):
    """The model one session runs on: a tier from ``factory.yaml`` plus its name (§7.16)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tier: str = Field(min_length=1)
    model: str = Field(min_length=1)
    effort: str = Field(min_length=1)
    max_turns: int = Field(gt=0)
    price_per_mtok: Prices

    @classmethod
    def for_role(cls, config: FactoryConfig, role: Role, replan: bool = False) -> ModelSpec:
        """The spec for ``role``. ``replan=True`` moves the implementer to the re-plan tier."""
        tier_obj = config.model_for(role, replan=replan)  # raises ConfigError on unknown role
        if replan and role == Role.IMPLEMENTER:
            tier = config.models.implementer_replan_tier
        else:
            tier = config.models.roles[role]
        return cls(tier=tier, **tier_obj.model_dump())


class SessionResult(BaseModel):
    """What one agent session returns to the orchestrator.

    Every field is a plain JSON value, so a result can go into the run state and the
    handoff record unchanged. ``structured_output`` is the role's output (research note,
    plan, verdict) already validated against the requested schema and dumped to JSON;
    ``agent_notes`` is the agent's ``agentNotes`` block (§7.8), validated by the records
    layer (E1-S7-T1).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: SessionStatus
    files_changed: list[str] = Field(default_factory=list)
    #: Check name to result, e.g. ``{"lint": "pass"}`` (§7.8 ``verified.checks``).
    checks: dict[str, str] = Field(default_factory=dict)
    cost_usd: float = Field(default=0.0, ge=0)
    cost_method: CostMethod = CostMethod.SDK
    #: Spend the LLM proxy recorded for the session key (§7.17); ``None`` if not read.
    proxy_cost_usd: float | None = Field(default=None, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    #: The model ID the session actually ran on.
    model: str = Field(min_length=1)
    structured_output: dict[str, Any] | None = None
    agent_notes: dict[str, Any] = Field(default_factory=dict)
    #: The session's tool calls in order, for tracing (decision 0042). Each is
    #: ``{tool, call_id, arguments, status, started_at, ended_at}``: ``status`` is
    #: ``ok``, ``error``, ``rejected``, or ``none`` (no result seen); times are ISO strings
    #: or ``None``; long argument strings are shortened.
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    #: Tool calls a builder guard blocked, as ``guards.guard_blocks_from_events`` reads
    #: them (``guard``, ``rule``, ``reason``, ...). Any block escalates the task after
    #: the session: ``secrets`` with ``STUCK-SAFETY``, the others with ``STUCK-POLICY``
    #: (decision 0044).
    guard_blocks: list[dict[str, Any]] = Field(default_factory=list)
    #: Why a ``stopped`` session stopped, when a limit ended it: one of
    #: :data:`STOP_REASONS`. A ``timeout`` escalates the task with ``STUCK-LIMIT``; a
    #: ``context_limit`` or ``max_turns`` stop is continued by a fresh session of the same
    #: step with the stopped one's summary, and is not a failure (decisions 0039, 0121);
    #: a ``loop`` gets one fresh retry, then escalates ``STUCK-LIMIT`` (decision 0121);
    #: ``max_budget`` ends the session ``stopped`` and it is tried again (decision 0045).
    stop_reason: str | None = None
    #: Prompt tokens of the session's last model call (for a ``context_limit`` stop, the
    #: call that reached the limit), and the context window the SDK reported for it.
    #: ``None`` when unknown; a window of ``0`` means the SDK did not know it.
    context_tokens: int | None = Field(default=None, ge=0)
    context_window: int | None = Field(default=None, ge=0)
    #: For a ``context_limit`` or ``max_turns`` stop: the session's own compressed summary
    #: of what it read, found, and had left to do, for the fresh session of the same step
    #: (decisions 0110, 0121). ``None`` when the summary call failed or the session did
    #: not stop at one of those limits.
    context_summary: str | None = None


#: The session hit its tier's ``max_turns`` (the SDK's ``MaxIterationsReached``).
STOP_MAX_TURNS = "max_turns"
#: The SDK's stuck detector found the session repeating itself (decision 0121): the same
#: action and observation, the same error, or a monologue.
STOP_LOOP = "loop"
#: The session hit its spend limit (the SDK's ``MaxBudgetReached``).
STOP_MAX_BUDGET = "max_budget"
#: The session ran past ``llm_proxy.session_key_ttl_minutes`` and its key was revoked.
STOP_TIMEOUT = "timeout"
#: A model call's prompt reached ``limits.context_fraction`` of the context window
#: (decision 0039).
STOP_CONTEXT_LIMIT = "context_limit"
STOP_REASONS: frozenset[str] = frozenset(
    {STOP_MAX_TURNS, STOP_MAX_BUDGET, STOP_TIMEOUT, STOP_CONTEXT_LIMIT, STOP_LOOP}
)
#: Stops a fresh session of the same step continues, with no failure counted (owner,
#: decision 0121): the session ran out of room, not out of ideas.
CONTINUE_STOP_REASONS: frozenset[str] = frozenset({STOP_CONTEXT_LIMIT, STOP_MAX_TURNS})
#: Fresh retries a step gets after a ``loop`` stop; the next loop escalates (decision 0121).
LOOP_RETRIES = 1


def continues(result: SessionResult) -> bool:
    """Whether ``result`` is a stop a fresh session of the same step carries on."""
    return result.status == SessionStatus.STOPPED and result.stop_reason in CONTINUE_STOP_REASONS


def looped(result: SessionResult) -> bool:
    """Whether the SDK's stuck detector ended ``result`` (decision 0121)."""
    return result.status == SessionStatus.STOPPED and result.stop_reason == STOP_LOOP


def context_limit_tokens(window: int, fraction: float) -> int:
    """The prompt size, in tokens, that ends a session: ``fraction`` of ``window``."""
    return math.ceil(window * fraction)


class AgentRunner(Protocol):
    """Runs one role's session on one task and returns its result."""

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        """Run one session.

        ``output_schema``, when given, is the Pydantic model the session's structured
        output must validate against; the result's ``structured_output`` then holds the
        validated output as JSON (``None`` if the session failed).
        """
        ...
