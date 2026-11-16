"""Unit tests for OpenHandsAgentRunner's SDK wiring, status, and cost (brief §7.11, §7.16, §7.17).

No model is called: the SDK objects are built and inspected offline, and sessions run on a
scripted executor against the local fake proxy.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fake_proxy import (
    ADMIN_KEY,
    Budget,
    FakeProxyState,
    ScriptedExecutor,
    fake_proxy,
    make_config,
    make_runner,
)
from pydantic import BaseModel, SecretStr, ValidationError

from factory.agents.openhands_runner import (
    BuilderContainerExecutor,
    ExecutionOutcome,
    ExecutionRequest,
    InProcessExecutor,
    LlmSettings,
    OpenHandsAgentRunner,
    build_agent,
    build_llm,
    computed_cost,
    costs_match,
    finish_schema,
    map_status,
    outcome_from_conversation,
    sdk_model_name,
    session_cost,
    split_finish,
    tool_calls_from_events,
)
from factory.agents.proxy_keys import ProxyAdminClient
from factory.agents.runner import AgentRunner, ModelSpec
from factory.config import Prices
from factory.db.models import CostMethod, Role, SessionStatus

PRICES = Prices(input=2.0, output=10.0)


class Verdict(BaseModel):
    verdict: str
    reasons: list[str]


@pytest.fixture
def proxy() -> Iterator[tuple[str, FakeProxyState]]:
    with fake_proxy() as served:
        yield served


@pytest.fixture
def prompts(tmp_path: Path) -> Path:
    folder = tmp_path / "prompts"
    folder.mkdir()
    for role in Role:
        (folder / f"{role.value}.md").write_text(f"You are the {role.value}.", encoding="utf-8")
    return folder


def _settings(base_url: str = "http://llm-proxy:4000") -> LlmSettings:
    return LlmSettings(
        model="litellm_proxy/claude-haiku-5-5",
        base_url=base_url,
        api_key=SecretStr("sk-session-9"),
        effort="medium",
        usage_id="factory/run1/T1/implementer/1",
    )


# --- SDK wiring -------------------------------------------------------------------


def test_llm_uses_proxy_base_url_session_key_model_and_effort(
    monkeypatch: pytest.MonkeyPatch, proxy: tuple[str, FakeProxyState]
) -> None:
    url, _ = proxy
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-must-not-be-used")
    llm = build_llm(_settings(url))
    assert llm.base_url == url
    assert isinstance(llm.api_key, SecretStr)
    assert llm.api_key.get_secret_value() == "sk-session-9"
    assert llm.model == "litellm_proxy/claude-haiku-5-5"
    assert llm.reasoning_effort == "medium"
    assert llm.usage_id == "factory/run1/T1/implementer/1"


def test_sdk_model_name_prefixes_the_tier_model() -> None:
    spec = ModelSpec(
        tier="cheap", model="claude-haiku-5-5", effort="medium", max_turns=60, price_per_mtok=PRICES
    )
    assert sdk_model_name(spec) == "litellm_proxy/claude-haiku-5-5"


def _dump(parsed: BaseModel | dict[str, Any]) -> dict[str, Any]:
    """A parsed ``finish`` response as the runner reads it (wire names)."""
    if isinstance(parsed, BaseModel):
        return parsed.model_dump(mode="json", by_alias=True)
    return parsed


NOTES = {"summary": "Added the verdict", "followUps": ["Cover @AC-002 next"]}
FULL_NOTES = {
    "summary": "Added the verdict",
    "decisions": [],
    "interfaces": [],
    "followUps": ["Cover @AC-002 next"],
    "openQuestions": [],
}


def test_finish_tool_carries_the_output_schema_and_notes(
    tmp_path: Path, proxy: tuple[str, FakeProxyState]
) -> None:
    url, _ = proxy
    from openhands.sdk import Conversation

    agent = build_agent(build_llm(_settings(url)), Verdict)
    assert agent.include_default_tools == []
    conversation = Conversation(agent=agent, workspace=str(tmp_path), visualizer=None)
    try:
        conversation._ensure_agent_ready()  # private: initialises tools without a model call
        finish = conversation.agent.tools_map["finish"]
        assert finish.response_schema is finish_schema(Verdict)
        params = finish.to_openai_tool()["function"]["parameters"]
        assert {"output", "agentNotes"} <= set(params["properties"])
        assert {"output", "agentNotes"} <= set(params["required"])
        action = finish.action_from_arguments(
            {
                "message": "done",
                "output": {"verdict": "approve", "reasons": ["AC-001"]},
                "agentNotes": NOTES,
            }
        )
        raw = _dump(finish.parse_response(action))
        assert split_finish(raw, Verdict) == (
            {"verdict": "approve", "reasons": ["AC-001"]},
            FULL_NOTES,
        )
        with pytest.raises(ValidationError):  # the notes are required
            finish.action_from_arguments(
                {"message": "done", "output": {"verdict": "approve", "reasons": []}}
            )
    finally:
        conversation.close()


def test_without_role_schema_finish_still_carries_notes(
    tmp_path: Path, proxy: tuple[str, FakeProxyState]
) -> None:
    from openhands.sdk import Conversation

    agent = build_agent(build_llm(_settings(proxy[0])), None)
    assert agent.include_default_tools == []
    conversation = Conversation(agent=agent, workspace=str(tmp_path), visualizer=None)
    try:
        conversation._ensure_agent_ready()
        finish = conversation.agent.tools_map["finish"]
        assert finish.response_schema is finish_schema(None)
        properties = finish.to_openai_tool()["function"]["parameters"]["properties"]
        assert "output" not in properties
        action = finish.action_from_arguments({"message": "done", "agentNotes": NOTES})
        raw = _dump(finish.parse_response(action))
        assert split_finish(raw, None) == (None, FULL_NOTES)
    finally:
        conversation.close()


def test_split_finish_keeps_each_part_on_its_own() -> None:
    assert split_finish(None, Verdict) == (None, {})
    bad_output = {"output": {"verdict": 1}, "agentNotes": NOTES}
    assert split_finish(bad_output, Verdict) == (None, FULL_NOTES)
    bad_notes = {"output": {"verdict": "x", "reasons": []}, "agentNotes": {"mood": "good"}}
    assert split_finish(bad_notes, Verdict) == ({"verdict": "x", "reasons": []}, {})
    assert split_finish({"output": {"verdict": "x", "reasons": []}}, None) == (None, {})


def test_outcome_of_a_conversation_that_never_ran(
    tmp_path: Path, proxy: tuple[str, FakeProxyState]
) -> None:
    url, _ = proxy
    from openhands.sdk import Conversation

    agent = build_agent(build_llm(_settings(url)), Verdict)
    conversation = Conversation(agent=agent, workspace=str(tmp_path), visualizer=None)
    try:
        outcome = outcome_from_conversation(conversation, Verdict)
    finally:
        conversation.close()
    assert outcome.status == SessionStatus.STOPPED  # idle, never finished
    assert outcome.structured_output is None
    assert (outcome.llm_calls, outcome.priced_calls, outcome.sdk_cost_usd) == (0, 0, 0.0)


@pytest.mark.parametrize(
    ("status", "code", "missing", "expected"),
    [
        ("finished", None, False, SessionStatus.DONE),
        ("finished", None, True, SessionStatus.FAILED),  # schema asked, nothing valid returned
        ("error", "MaxIterationsReached", False, SessionStatus.STOPPED),
        ("error", "MaxBudgetReached", False, SessionStatus.STOPPED),
        ("error", "LLMAuthenticationError", False, SessionStatus.FAILED),
        ("stuck", None, False, SessionStatus.FAILED),
        ("paused", None, False, SessionStatus.STOPPED),
        ("waiting_for_confirmation", None, False, SessionStatus.STOPPED),
    ],
)
def test_map_status(status: str, code: str | None, missing: bool, expected: SessionStatus) -> None:
    assert map_status(status, code, missing) == expected


# --- executors --------------------------------------------------------------------


def test_runner_rejects_an_executor_not_pointed_at_the_proxy(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _ = proxy
    with pytest.raises(ValueError, match="not a configured LLM proxy address"):
        OpenHandsAgentRunner(
            make_config(url),
            "run1",
            ProxyAdminClient(url, SecretStr(ADMIN_KEY)),
            ScriptedExecutor("https://api.anthropic.com"),
            Budget(1.0, 1.0),
            prompts_dir=prompts,
        )


def test_container_proxy_address_is_accepted(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _ = proxy
    config = make_config(url)
    runner: AgentRunner = OpenHandsAgentRunner(
        config,
        "run1",
        ProxyAdminClient(url, SecretStr(ADMIN_KEY)),
        BuilderContainerExecutor(config.llm_proxy.url_for_containers),
        Budget(1.0, 1.0),
        prompts_dir=prompts,
    )
    assert isinstance(runner, OpenHandsAgentRunner)


def test_every_request_llm_uses_the_executor_proxy_url_and_session_key(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _ = proxy
    executor = ScriptedExecutor(url)
    runner = make_runner(url, executor, prompts)
    spec = ModelSpec.for_role(runner.config, Role.IMPLEMENTER)
    runner.run_session(Role.IMPLEMENTER, Path("bundles/S1/T1.json"), "T1", spec, None)
    (request,) = executor.requests
    assert request.llm.base_url == url
    assert request.llm.api_key.get_secret_value() == "sk-session-1"
    assert request.llm.model == "litellm_proxy/claude-haiku-5-5"
    assert request.llm.effort == spec.effort
    assert request.max_turns == spec.max_turns
    assert "You are the implementer." in request.instruction
    assert "/bundle/T1.json" in request.instruction


def test_missing_role_prompt_stops_before_any_key_is_issued(
    proxy: tuple[str, FakeProxyState], tmp_path: Path
) -> None:
    url, state = proxy
    runner = make_runner(url, ScriptedExecutor(url), tmp_path / "empty")
    with pytest.raises(NotImplementedError, match="no system prompt"):
        runner.run_session(
            Role.PLANNER,
            Path("b/T1.json"),
            "T1",
            ModelSpec.for_role(runner.config, Role.PLANNER),
            None,
        )
    assert state.requests == []


def test_builder_container_executor_is_a_stub() -> None:
    executor = BuilderContainerExecutor("http://llm-proxy:4000")
    assert executor.bundle_path_for_agent(Path("x/y/T7.json")) == "/bundle/T7.json"
    request = ExecutionRequest(
        role=Role.FIX, task_id="T7", instruction="x", llm=_settings(), max_turns=1, max_budget_usd=1
    )
    with pytest.raises(NotImplementedError, match="E1-S5-T1"):
        executor.execute(request)


def test_in_process_executor_shows_the_host_bundle_path(tmp_path: Path) -> None:
    executor = InProcessExecutor("http://localhost:4000", tmp_path)
    assert executor.bundle_path_for_agent(tmp_path / "T1.json") == str(tmp_path / "T1.json")


# --- cost -------------------------------------------------------------------------


def test_sdk_cost_used_when_every_call_was_priced() -> None:
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=3,
        priced_calls=3,
        sdk_cost_usd=0.0123,
        input_tokens=1000,
        output_tokens=100,
    )
    assert session_cost(outcome, PRICES) == (0.0123, CostMethod.SDK)


def test_cost_computed_from_tokens_when_a_call_was_unpriced() -> None:
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=2,
        priced_calls=1,
        sdk_cost_usd=0.001,
        input_tokens=1_000_000,
        output_tokens=100_000,
    )
    cost, method = session_cost(outcome, PRICES)
    assert method == CostMethod.COMPUTED
    assert cost == pytest.approx(2.0 + 1.0)  # 1M in at $2/M + 0.1M out at $10/M


def test_computed_cost() -> None:
    assert computed_cost(500_000, 50_000, PRICES) == pytest.approx(1.5)


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [(0.0, 0.0, True), (1.0, 1.005, True), (1.0, 1.02, False), (0.0, 0.0000005, True)],
)
def test_costs_match(a: float, b: float, same: bool) -> None:
    assert costs_match(a, b, abs_tolerance=1e-6, rel_tolerance=0.01) is same


def _run_with_spend(
    url: str, state: FakeProxyState, prompts: Path, outcome: ExecutionOutcome, spend: float
) -> tuple[Any, list[tuple[str, str, dict[str, Any]]]]:
    events: list[tuple[str, str, dict[str, Any]]] = []
    runner = make_runner(url, ScriptedExecutor(url, outcome), prompts, events=events)
    state.spend["sk-session-1"] = spend
    spec = ModelSpec.for_role(runner.config, Role.IMPLEMENTER)
    return runner.run_session(Role.IMPLEMENTER, Path("b/T1.json"), "T1", spec, None), events


def test_matching_proxy_spend_logs_no_event(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=1,
        priced_calls=1,
        sdk_cost_usd=0.05,
        context_tokens=1_000,
        context_window=1_000_000,
    )
    result, events = _run_with_spend(url, state, prompts, outcome, spend=0.05)
    assert result.cost_usd == 0.05
    assert result.cost_method == CostMethod.SDK
    assert result.proxy_cost_usd == 0.05
    assert events == []


def test_session_result_carries_the_agent_notes(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=1,
        priced_calls=1,
        sdk_cost_usd=0.05,
        agent_notes=FULL_NOTES,
    )
    result, _ = _run_with_spend(url, state, prompts, outcome, spend=0.05)
    assert result.agent_notes == FULL_NOTES
    assert result.structured_output is None


def test_session_result_carries_the_tool_calls(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    calls = [
        {
            "tool": "terminal",
            "call_id": "c1",
            "arguments": {"command": "ls"},
            "status": "ok",
            "started_at": None,
            "ended_at": None,
        }
    ]
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=1,
        priced_calls=1,
        sdk_cost_usd=0.05,
        tool_calls=calls,
    )
    result, _ = _run_with_spend(url, state, prompts, outcome, spend=0.05)
    assert result.tool_calls == calls


def test_tool_calls_are_read_from_sdk_events_in_call_order() -> None:
    """Each call is matched to its result by call ID; secrets and ``finish`` notes stay out."""
    from openhands.sdk.event import (
        ActionEvent,
        AgentErrorEvent,
        ObservationEvent,
        UserRejectObservation,
    )
    from openhands.sdk.llm.message import MessageToolCall
    from openhands.tools.terminal import TerminalAction, TerminalObservation

    def action(call_id: str, tool: str, arguments: str, at: str) -> ActionEvent:
        return ActionEvent(
            thought=[],
            action=TerminalAction(command="ignored when arguments parse"),
            tool_name=tool,
            tool_call_id=call_id,
            tool_call=MessageToolCall(
                id=call_id, name=tool, arguments=arguments, origin="completion"
            ),
            llm_response_id="r1",
            timestamp=at,
        )

    secret = "sk-" + "s" * 30
    events = [
        action("c1", "terminal", '{"command": "ls src"}', "2026-11-15T10:00:00"),
        action(
            "c2",
            "terminal",
            '{"command": "echo ' + secret + '", "api_key": "abc12345"}',
            "2026-11-15T10:00:02",
        ),
        action(
            "c3",
            "file_editor",
            '{"path": "a.py", "file_text": "' + "x" * 900 + '"}',
            "2026-11-15T10:00:04",
        ),
        action("c4", "terminal", "not json", "2026-11-15T10:00:06"),
        action("c5", "finish", '{"agentNotes": {"summary": "free text"}}', "2026-11-15T10:00:08"),
        ObservationEvent(
            tool_name="terminal",
            tool_call_id="c1",
            action_id="a1",
            observation=TerminalObservation.from_text("src", command="ls src"),
            timestamp="2026-11-15T10:00:01",
        ),
        UserRejectObservation(
            tool_name="terminal",
            tool_call_id="c2",
            action_id="a2",
            rejection_reason="guard",
            timestamp="2026-11-15T10:00:03",
        ),
        AgentErrorEvent(
            tool_name="file_editor",
            tool_call_id="c3",
            error="boom",
            timestamp="2026-11-15T10:00:05",
        ),
    ]
    calls = tool_calls_from_events(events)
    assert [(c["tool"], c["call_id"], c["status"]) for c in calls] == [
        ("terminal", "c1", "ok"),
        ("terminal", "c2", "rejected"),
        ("file_editor", "c3", "error"),
        ("terminal", "c4", "none"),
        ("finish", "c5", "none"),
    ]
    assert calls[0]["arguments"] == {"command": "ls src"}
    assert (calls[0]["started_at"], calls[0]["ended_at"]) == (
        "2026-11-15T10:00:00",
        "2026-11-15T10:00:01",
    )
    assert secret not in str(calls[1]) and calls[1]["arguments"]["api_key"] == "[REDACTED]"
    assert len(calls[2]["arguments"]["file_text"]) < 600
    assert calls[3]["arguments"]["command"] == "ignored when arguments parse"  # from the action
    assert calls[4]["arguments"] == {}  # the finish call holds the agent's notes
    assert calls[3]["ended_at"] is None


def test_proxy_spend_mismatch_logs_event_with_both_numbers(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, state = proxy
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE,
        llm_calls=1,
        priced_calls=0,
        input_tokens=100_000,
        output_tokens=10_000,
        context_tokens=100_000,
        context_window=1_000_000,
    )
    result, events = _run_with_spend(url, state, prompts, outcome, spend=0.5)
    # cheap tier in the template: $0.10/M in, $0.50/M out
    assert result.cost_method == CostMethod.COMPUTED
    assert result.cost_usd == pytest.approx(0.015)
    ((kind, _, data),) = events
    assert kind == "cost_mismatch"
    assert data["factory_cost_usd"] == pytest.approx(0.015)
    assert data["proxy_cost_usd"] == 0.5
    assert data["cost_method"] == "computed"
    assert "sk-session-1" not in str(events)
