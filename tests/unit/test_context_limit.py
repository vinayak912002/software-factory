"""The context limit: end a large session and run the step again (decisions 0039, 0048).

Three layers:

- **SDK.** A real ``LocalConversation`` runs on a scripted ``TestLLM`` that reports a
  chosen prompt size and context window for each call, so :class:`ContextGuard` is
  tested against the SDK's own run loop, offline.
- **Runner.** :class:`OpenHandsAgentRunner` on a scripted executor and the fake proxy:
  the request carries ``limits.context_fraction``, and the result and events carry the
  token counts.
- **Chain.** The real RPI graph with :class:`FakeAgentRunner` over a git worktree (the
  ``test_record_sink`` harness): restart with the record in the bundle, edits kept,
  tries not used up, the cap, and reruns.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_proxy import FakeProxyState, ScriptedExecutor, fake_proxy, make_runner
from langgraph.checkpoint.memory import InMemorySaver
from openhands.sdk import Agent, Tool
from openhands.sdk.context.condenser import NoOpCondenser
from openhands.sdk.llm import Message, MessageToolCall, TextContent
from openhands.sdk.testing import TestLLM
from pydantic import PrivateAttr, SecretStr, ValidationError
from test_record_sink import RUN_ID, Chain, init_repo
from test_rpi_chain import (
    CRITERIA,
    DESIGN,
    ENV,
    FAILED,
    KEY,
    NOTE,
    PASS,
    PLAN,
    POLICY,
    RULES,
    STORY,
    TEMPLATE,
    done,
    make_config,
    scripts,
)

from factory.agents.fake_runner import FakeSession
from factory.agents.openhands_runner import (
    CONTEXT_LIMIT_EVENT,
    CONTEXT_WINDOW_UNKNOWN_EVENT,
    FINISH_REMINDER_EVENT,
    FINISH_REMINDERS,
    ContextGuard,
    ExecutionOutcome,
    ExecutionRequest,
    LlmSettings,
    run_agent,
    stop_reason,
)
from factory.agents.runner import (
    STOP_CONTEXT_LIMIT,
    ModelSpec,
    SessionResult,
    context_limit_tokens,
)
from factory.config import (
    CONTEXT_FRACTION_DEFAULT,
    CONTEXT_RESTARTS_DEFAULT,
    ConfigError,
    FactoryConfig,
    load_config,
)
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.stop_codes import EscalationRequest
from factory.graph.builder import compile_rpi_graph
from factory.rpi.nodes import (
    CONTEXT_RESTART_EVENT,
    CONTEXT_RESTARTS_LIMIT,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    validate_rpi_state,
)
from factory.spec import SpecIndex, build_spec_index

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE_CONFIG = REPO_ROOT / "tests" / "fixtures" / "smoke-pack" / "smoke-factory.yaml"
WINDOW = 1_000_000
LIMIT = 500_000  # 0.5 of the window
R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER
NOTES = {"summary": "Read BR-01 and half of the cache code."}


def ctx_stop(tokens: int = 520_000, notes: dict[str, Any] | None = None) -> SessionResult:
    """A session the runner ended at the context limit."""
    return SessionResult(
        status=SessionStatus.STOPPED,
        model="fake-model",
        stop_reason=STOP_CONTEXT_LIMIT,
        context_tokens=tokens,
        context_window=WINDOW,
        agent_notes=notes if notes is not None else NOTES,
    )


# --- config -------------------------------------------------------------------------------


def _limits_yaml(tmp_path: Path, **changes: Any) -> Path:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    for key, value in changes.items():
        if value is None:
            data["limits"].pop(key, None)
        else:
            data["limits"][key] = value
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_context_limits_default_to_half_the_window_and_two_restarts(tmp_path: Path) -> None:
    config = load_config(
        _limits_yaml(tmp_path, context_fraction=None, context_restarts=None), environ=ENV
    )
    assert config.limits.context_fraction == CONTEXT_FRACTION_DEFAULT == 0.5
    assert config.limits.context_restarts == CONTEXT_RESTARTS_DEFAULT == 2


@pytest.mark.parametrize(
    ("path", "restarts"), [(TEMPLATE, None), (SMOKE_CONFIG, 2)], ids=["example", "smoke"]
)
def test_shipped_configs_set_the_context_limits(path: Path, restarts: int | None) -> None:
    # The example carries the owner's rule (decision 0110): no cap on context restarts.
    limits = yaml.safe_load(path.read_text(encoding="utf-8"))["limits"]
    assert limits["context_fraction"] == 0.5 and limits["context_restarts"] == restarts


def test_null_context_restarts_means_no_cap(tmp_path: Path) -> None:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["limits"]["context_restarts"] = None
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert load_config(path, environ=ENV).limits.context_restarts is None


@pytest.mark.parametrize(
    ("key", "value", "ok"),
    [
        ("context_fraction", 1, True),
        ("context_fraction", 0.01, True),
        ("context_fraction", 0, False),
        ("context_fraction", 1.5, False),
        ("context_restarts", 0, True),
        ("context_restarts", -1, False),
    ],
)
def test_context_limit_bounds(tmp_path: Path, key: str, value: float, ok: bool) -> None:
    path = _limits_yaml(tmp_path, **{key: value})
    if ok:
        assert getattr(load_config(path, environ=ENV).limits, key) == value
    else:
        with pytest.raises((ConfigError, ValidationError)):
            load_config(path, environ=ENV)


# --- SDK: ContextGuard on a real LocalConversation ----------------------------------------


class SizedLLM(TestLLM):
    """A ``TestLLM`` that records each call's usage as the SDK's telemetry would."""

    _sizes: list[tuple[int, int]] = PrivateAttr(default_factory=list)
    _last_messages: list[Message] = PrivateAttr(default_factory=list)

    def completion(self, *args: Any, **kwargs: Any) -> Any:
        n = self._call_count
        self._last_messages = list(kwargs.get("messages", args[0] if args else []))
        response = super().completion(*args, **kwargs)
        prompt, window = self._sizes[n]
        self.metrics.add_token_usage(
            prompt_tokens=prompt,
            completion_tokens=10,
            cache_read_tokens=0,
            cache_write_tokens=0,
            context_window=window,
            response_id=f"r{n}",
        )
        return response


def _call(i: int, tool: str, arguments: dict[str, Any]) -> Message:
    return Message(
        role="assistant",
        content=[TextContent(text="")],
        tool_calls=[
            MessageToolCall(
                id=f"c{i}", name=tool, arguments=json.dumps(arguments), origin="completion"
            )
        ],
    )


def _think(i: int) -> Message:
    return _call(i, "think", {"thought": f"step {i}"})


def _finish(i: int) -> Message:
    return _call(i, "finish", {"message": "done"})


def _agent(messages: list[Message], sizes: list[int | tuple[int, int]], **kw: Any) -> Agent:
    llm = SizedLLM.from_messages(list(messages))
    assert isinstance(llm, SizedLLM)
    llm._sizes = [s if isinstance(s, tuple) else (s, WINDOW) for s in sizes]
    return Agent(
        llm=llm,
        tools=[Tool(name="FinishTool")],
        include_default_tools=["ThinkTool"],
        **kw,
    )


def _request(fraction: float = 0.5, max_turns: int = 50) -> ExecutionRequest:
    return ExecutionRequest(
        role=Role.RESEARCHER,
        task_id=KEY,
        instruction="Research the task.",
        llm=LlmSettings(
            model="litellm_proxy/claude-haiku-5-5",
            base_url="http://llm-proxy:4000",
            api_key=SecretStr("sk-test"),
            effort="medium",
            usage_id="t",
        ),
        max_turns=max_turns,
        max_budget_usd=1.0,
        context_fraction=fraction,
    )


def _calls(agent: Agent) -> int:
    llm = agent.llm
    assert isinstance(llm, SizedLLM)
    return llm._call_count


def test_under_the_limit_the_session_runs_to_its_finish(tmp_path: Path) -> None:
    agent = _agent([_think(0), _think(1), _finish(2)], [100_000, 300_000, LIMIT - 1])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.DONE and not outcome.context_limited
    assert stop_reason(outcome) is None
    assert (outcome.context_tokens, outcome.context_window) == (LIMIT - 1, WINDOW)
    assert _calls(agent) == 3


def test_at_exactly_the_limit_the_session_stops_after_that_step(tmp_path: Path) -> None:
    agent = _agent(
        [_think(0), _think(1), _think(2), _think(3), _finish(4)],
        [100_000, 300_000, LIMIT, 600_000, 700_000],
    )
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.STOPPED and outcome.context_limited
    assert stop_reason(outcome) == STOP_CONTEXT_LIMIT
    assert (outcome.context_tokens, outcome.context_window) == (LIMIT, WINDOW)
    # No agent step after the one that reached the limit; one summary call (decision 0110).
    assert _calls(agent) == 4
    # The step that reached the limit still ran its tool call to the end.
    thinks = [c for c in outcome.tool_calls if c["tool"] == "think"]
    assert len(thinks) == 3 and all(c["status"] == "ok" for c in thinks)


def test_the_fraction_comes_from_the_request(tmp_path: Path) -> None:
    agent = _agent([_think(0), _think(1), _finish(2)], [100_000, 250_000, 260_000])
    outcome = run_agent(_request(fraction=0.25), agent, tmp_path)
    assert outcome.context_limited and outcome.context_tokens == 250_000
    assert _calls(agent) == 3  # two steps, then the summary call (decision 0110)


def test_a_session_that_finishes_on_the_step_that_reached_the_limit_is_done(
    tmp_path: Path,
) -> None:
    agent = _agent([_think(0), _finish(1)], [100_000, 900_000])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.DONE and not outcome.context_limited
    assert stop_reason(outcome) is None


def test_the_context_stop_wins_over_a_turn_limit_on_the_same_step(tmp_path: Path) -> None:
    agent = _agent([_think(0), _think(1), _think(2)], [100_000, LIMIT, LIMIT])
    outcome = run_agent(_request(max_turns=2), agent, tmp_path)
    assert outcome.error_code == "MaxIterationsReached"  # the SDK saw both
    assert outcome.status == SessionStatus.STOPPED and stop_reason(outcome) == STOP_CONTEXT_LIMIT


def test_an_unknown_window_never_stops_the_session(tmp_path: Path) -> None:
    agent = _agent([_think(0), _finish(1)], [(900_000, 0), (950_000, 0)])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.DONE and not outcome.context_limited
    assert outcome.context_window == 0


def test_an_agent_with_a_condenser_is_refused(tmp_path: Path) -> None:
    agent = _agent([_finish(0)], [1], condenser=NoOpCondenser())
    with pytest.raises(ValueError, match="without a condenser"):
        run_agent(_request(), agent, tmp_path)


def test_the_guard_fires_once_and_ignores_events_without_a_new_call() -> None:
    class Conversation:
        def __init__(self) -> None:
            self.pauses = 0
            self.agent = type("A", (), {"llm": type("L", (), {"metrics": self})()})()
            self.token_usages: list[Any] = []

        def pause(self) -> None:
            self.pauses += 1

    usage = type("U", (), {"prompt_tokens": LIMIT, "context_window": WINDOW})
    conversation = Conversation()
    guard = ContextGuard(0.5)
    guard.attach(conversation)
    guard(None)  # no call yet
    conversation.token_usages.append(usage())
    for _ in range(3):
        guard(None)
    conversation.token_usages.append(usage())
    guard(None)
    assert conversation.pauses == 1 and guard.fired
    with pytest.raises(ValueError):
        ContextGuard(0)


def test_limit_tokens_round_up() -> None:
    assert context_limit_tokens(WINDOW, 0.5) == LIMIT
    assert context_limit_tokens(3, 0.5) == 2


# --- runner -------------------------------------------------------------------------------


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


def _run(
    url: str, prompts: Path, outcome: ExecutionOutcome
) -> tuple[SessionResult, list[tuple[str, str, dict[str, Any]]], ScriptedExecutor]:
    events: list[tuple[str, str, dict[str, Any]]] = []
    executor = ScriptedExecutor(url, outcome)
    runner = make_runner(url, executor, prompts, events=events)
    spec = ModelSpec.for_role(runner.config, Role.RESEARCHER)
    result = runner.run_session(Role.RESEARCHER, Path("b/T1.json"), "T1", spec, None)
    return result, events, executor


def test_runner_passes_the_fraction_and_reports_the_context_stop(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _state = proxy
    outcome = ExecutionOutcome(
        status=SessionStatus.STOPPED,
        llm_calls=3,
        priced_calls=3,
        context_limited=True,
        context_tokens=520_000,
        context_window=WINDOW,
    )
    result, events, executor = _run(url, prompts, outcome)
    (request,) = executor.requests
    assert request.context_fraction == 0.5
    assert result.status == SessionStatus.STOPPED and result.stop_reason == STOP_CONTEXT_LIMIT
    assert (result.context_tokens, result.context_window) == (520_000, WINDOW)
    ((_kind, message, data),) = [e for e in events if e[0] == CONTEXT_LIMIT_EVENT]
    assert "520000" in message
    assert data["prompt_tokens"] == 520_000 and data["context_window"] == WINDOW
    assert data["limit_tokens"] == LIMIT and data["context_fraction"] == 0.5
    assert data["session"] == "factory/run1/T1/researcher/1"


def test_runner_under_the_limit_writes_no_context_event(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _state = proxy
    outcome = ExecutionOutcome(
        status=SessionStatus.DONE, llm_calls=1, context_tokens=1_000, context_window=WINDOW
    )
    result, events, _executor = _run(url, prompts, outcome)
    assert result.stop_reason is None and result.context_tokens == 1_000
    assert [e[0] for e in events if e[0].startswith("context")] == []


@pytest.mark.parametrize("window", [0, None])
def test_runner_flags_a_session_whose_window_was_unknown(
    proxy: tuple[str, FakeProxyState], prompts: Path, window: int | None
) -> None:
    url, _state = proxy
    outcome = ExecutionOutcome(status=SessionStatus.DONE, llm_calls=2, context_window=window)
    _result, events, _executor = _run(url, prompts, outcome)
    assert [e[0] for e in events] == [CONTEXT_WINDOW_UNKNOWN_EVENT]


def test_runner_with_no_model_call_writes_no_context_event(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _state = proxy
    _result, events, _executor = _run(url, prompts, ExecutionOutcome(status=SessionStatus.FAILED))
    assert events == []


# --- the RPI chain ------------------------------------------------------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build = tmp_path / "pack" / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": RULES,
        "03-acceptance-criteria.md": CRITERIA,
        "06-technical-design.md": DESIGN,
        "10-autonomy-policy.md": POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    return tmp_path / "pack"


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


def chain_config(tmp_path: Path, pack: Path, **limits: Any) -> FactoryConfig:
    base = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["limits"]
    return make_config(tmp_path, pack, limits={**base, **limits})


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    # A cap of 2, so the cap tests below have one; the example has none (decision 0110).
    return chain_config(tmp_path, pack, context_restarts=2)


def worktree_dirs(config: FactoryConfig) -> tuple[Path, Path]:
    worktree = config.worktrees_dir(RUN_ID) / STORY
    init_repo(worktree, {"src/cache.rs": "// cache\n", ".gitignore": "*.log\n"})
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


class Run(Chain):
    """The record-sink chain plus escalation requests."""

    def __init__(self, config: FactoryConfig, index: SpecIndex, script: Any, **kw: Any) -> None:
        super().__init__(
            config,
            index,
            worktree_dirs(config),
            script,
            kw.pop("outcomes", None) or ["baseline", "pass"],
            **kw,
        )
        self.requests: list[EscalationRequest] = []
        self.rebuild(on_escalation=self.requests.append)

    def rebuild(self, **ctx: Any) -> None:
        self.ctx = RpiContext(**{**self.ctx.__dict__, **ctx})
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())

    def bundles(self, role: Role) -> list[dict[str, Any] | None]:
        return [c.bundle for c in self.fake.calls if c.role == role]

    def kinds(self) -> list[str]:
        return [e[0] for e in self.events]


def _previous(bundle: dict[str, Any] | None) -> dict[str, Any] | None:
    assert bundle is not None
    previous: dict[str, Any] | None = bundle.get("previous_session")
    return previous


def test_under_the_limit_nothing_changes(config: FactoryConfig, index: SpecIndex) -> None:
    run = Run(config, index, scripts())
    final = run.start()
    assert final["status"] == "done" and final["context_restarts"] == 0
    assert final["previous_session"] is None
    assert CONTEXT_RESTART_EVENT not in run.kinds()
    assert all(_previous(c.bundle) is None for c in run.fake.calls)


def test_a_research_session_over_the_limit_restarts_with_its_record(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[ctx_stop(), done(NOTE)]))
    final = run.start()

    assert final["status"] == "done"
    assert [c.role for c in run.fake.calls] == [R, R, P, C, IM]
    first, second = run.bundles(R)
    assert _previous(first) is None
    previous = _previous(second)
    assert previous is not None
    assert previous["session"] == f"{RUN_ID}/{STORY}/{KEY}/researcher/1"
    assert previous["status"] == "stopped"
    assert previous["agentNotes"]["summary"] == NOTES["summary"]
    # The same bundle otherwise: only previous_session was added.
    assert first is not None and second is not None
    assert {k: v for k, v in second.items() if k != "previous_session"} == first
    # The ended session's record was saved, as stopped.
    assert run.names()[0] == (R, 1, "stopped")
    # Once research succeeds, later steps get no previous_session.
    assert all(_previous(b) is None for b in run.bundles(P) + run.bundles(C) + run.bundles(IM))
    ((_, _, data),) = [e for e in run.events if e[0] == CONTEXT_RESTART_EVENT]
    assert data["step"] == "research" and data["session"] == 1 and data["restart"] == 1
    assert data["prompt_tokens"] == 520_000 and data["context_window"] == WINDOW
    assert data["limit_tokens"] == LIMIT


def test_implement_edits_survive_the_restart_and_reach_the_record(
    config: FactoryConfig, index: SpecIndex
) -> None:
    half = FakeSession(ctx_stop(notes={}), edits={"src/cache.rs": "// half done\n"})
    rest = done()  # the plan names only src/cache.rs; any other file stops (decision 0067)
    script = {**scripts(), (KEY, IM, 1): half, (KEY, IM, 2): rest}
    run = Run(config, index, script)
    final = run.start()

    assert final["status"] == "done"
    assert (run.worktree / "src" / "cache.rs").read_text(encoding="utf-8") == "// half done\n"
    previous = _previous(run.bundles(IM)[1])
    assert previous is not None and previous["status"] == "stopped"
    assert previous["verified"]["filesChanged"] == ["src/cache.rs"]
    implement = [n for n in run.names() if n[0] == IM]
    assert implement == [(IM, 1, "stopped"), (IM, 2, "done")]
    assert run.fake.unused_scripts() == []


def test_context_restarts_do_not_use_up_tries(config: FactoryConfig, index: SpecIndex) -> None:
    # attempts_per_check is 3: two failed tries plus two context stops is still under it.
    research = [FAILED, ctx_stop(), FAILED, ctx_stop(), done(NOTE)]
    run = Run(config, index, scripts(research=research))
    final = run.start()
    assert final["status"] == "done", final["stop_reason"]
    assert run.kinds().count(CONTEXT_RESTART_EVENT) == 2
    bundles = run.bundles(R)
    # Only the session right after a context stop carries the record.
    assert [_previous(b) is not None for b in bundles] == [False, False, True, False, True]


def test_failed_tries_still_escalate_at_their_own_limit(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[ctx_stop(), FAILED, FAILED, FAILED]))
    final = run.start()
    assert final["status"] == "escalated" and final["stop_code"] == StopCode.RETRY_LIMIT.value


def test_restart_number_context_restarts_plus_one_escalates_stuck_limit(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[ctx_stop(), ctx_stop(), ctx_stop(530_000)]))
    final = run.start()

    assert final["status"] == "escalated" and final["stop_code"] == StopCode.LIMIT.value
    assert final["stop_step"] == "research" and final["stop_detector"] == "check"
    details = final["stop_details"]
    assert details["limit"] == CONTEXT_RESTARTS_LIMIT and details["context_restarts"] == 2
    assert details["prompt_tokens"] == 530_000 and details["context_window"] == WINDOW
    assert details["limit_tokens"] == LIMIT
    (request,) = run.requests
    assert request.code == StopCode.LIMIT and request.details["prompt_tokens"] == 530_000
    assert [c.role for c in run.fake.calls] == [R, R, R]
    assert run.kinds().count(CONTEXT_RESTART_EVENT) == 2
    assert run.kinds()[-1] == "rpi_task_escalated"
    assert [n[2] for n in run.names()] == ["stopped"] * 3  # every ended session has a record


def test_zero_context_restarts_escalates_on_the_first_stop(
    tmp_path: Path, pack: Path, index: SpecIndex
) -> None:
    run = Run(
        chain_config(tmp_path, pack, context_restarts=0), index, scripts(research=[ctx_stop()])
    )
    final = run.start()
    assert final["stop_code"] == StopCode.LIMIT.value and len(run.fake.calls) == 1


def test_restarts_are_counted_per_step(config: FactoryConfig, index: SpecIndex) -> None:
    run = Run(
        config,
        index,
        scripts(
            research=[ctx_stop(), ctx_stop(), done(NOTE)],
            plans=[ctx_stop(), ctx_stop(), done(PLAN)],
            verdicts=[ctx_stop(), ctx_stop(), done(PASS)],
        ),
    )
    final = run.start()
    assert final["status"] == "done"
    assert run.kinds().count(CONTEXT_RESTART_EVENT) == 6


def test_a_rerun_after_a_crash_does_not_repeat_the_ended_session(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[ctx_stop(), done(NOTE)]))
    crashes = {"left": 1}
    sink = run.ctx.on_event
    assert sink is not None

    def crash_on_restart(kind: str, message: str, data: dict[str, Any]) -> None:
        sink(kind, message, data)
        if kind == CONTEXT_RESTART_EVENT and crashes["left"]:
            crashes["left"] -= 1
            raise RuntimeError("orchestrator killed")

    run.rebuild(on_event=crash_on_restart)
    with pytest.raises(RuntimeError, match="orchestrator killed"):
        run.start()
    assert len(run.fake.calls) == 1

    final = run.resume()
    assert final["status"] == "done"
    assert [c.role for c in run.fake.calls] == [R, R, P, C, IM]  # research 1 reused
    assert _previous(run.bundles(R)[1]) is not None


def _first_state_before(run: Run, step: str) -> RpiState:
    """The oldest checkpointed state just before ``step`` ran."""
    for snapshot in reversed(list(run.graph.get_state_history(run.thread))):
        if snapshot.next == (step,):
            return validate_rpi_state(snapshot.values)
    raise AssertionError(f"no checkpoint before {step}")


def test_the_node_that_saw_the_context_stop_is_safe_to_repeat(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[ctx_stop(), done(NOTE)]))
    run.start()
    calls = len(run.fake.calls)
    before = _first_state_before(run, "research")
    nodes = make_rpi_nodes(run.ctx)

    first = nodes["research"](before)
    second = nodes["research"](before)

    assert first == second
    assert first["next_step"] == "research" and first["context_restarts"] == 1
    assert "step_tries" not in first  # a context restart leaves the tries as they are
    assert len(run.fake.calls) == calls


# --- a session must end through finish (E3-S7-T2; decision 0077) ---------------------------


def _reply(text: str) -> Message:
    return Message(role="assistant", content=[TextContent(text=text)])


def test_a_session_that_ignores_the_reminder_is_failed(tmp_path: Path) -> None:
    # As K2 Horizon did: the model answered in text and never called finish, twice.
    agent = _agent(
        [_think(0), _reply("Here are the tests: def test_ac_001__x(): ..."), _reply("Done.")],
        [1, 2, 3],
    )
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.FAILED
    assert not finish_called_in(outcome)
    assert outcome.finish_reminders == FINISH_REMINDERS == 1
    assert _calls(agent) == 3  # one reminder, then no more


def test_a_reminded_session_that_then_calls_finish_is_done(tmp_path: Path) -> None:
    agent = _agent([_think(0), _reply("The note: ..."), _finish(2)], [1, 2, 3])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.DONE
    assert finish_called_in(outcome)
    assert outcome.finish_reminders == 1
    llm = agent.llm
    assert isinstance(llm, SizedLLM)
    # The reminder went to the model as a user message in the same conversation.
    sent = json.dumps([m.model_dump(mode="json") for m in llm._last_messages], default=str)
    assert "You stopped without calling the `finish` tool" in sent
    assert "The note: ..." in sent  # its earlier work is still in context


def test_a_session_that_calls_finish_is_not_reminded(tmp_path: Path) -> None:
    agent = _agent([_think(0), _finish(1)], [1, 2])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.DONE
    assert finish_called_in(outcome)
    assert outcome.finish_reminders == 0


def test_a_context_stop_is_not_reminded(tmp_path: Path) -> None:
    agent = _agent([_think(0), _think(1), _finish(2)], [100_000, LIMIT, LIMIT])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.context_limited and outcome.finish_reminders == 0
    assert _calls(agent) == 3  # two steps, then the summary call (decision 0110)


def finish_called_in(outcome: Any) -> bool:
    return any(call["tool"] == "finish" for call in outcome.tool_calls)


@pytest.mark.parametrize("status", [SessionStatus.DONE, SessionStatus.FAILED])
def test_runner_writes_a_finish_reminder_event(
    proxy: tuple[str, FakeProxyState], prompts: Path, status: SessionStatus
) -> None:
    url, _state = proxy
    outcome = ExecutionOutcome(status=status, finish_reminders=1)
    result, events, _executor = _run(url, prompts, outcome)
    assert result.status == status
    ((_kind, message, data),) = [e for e in events if e[0] == FINISH_REMINDER_EVENT]
    assert f"ended {status.value}" in message
    assert data == {
        "session": "factory/run1/T1/researcher/1",
        "role": "researcher",
        "task": "T1",
        "reminders": 1,
        "status": status.value,
    }


def test_runner_writes_no_reminder_event_without_a_reminder(
    proxy: tuple[str, FakeProxyState], prompts: Path
) -> None:
    url, _state = proxy
    _result, events, _executor = _run(url, prompts, ExecutionOutcome(status=SessionStatus.DONE))
    assert FINISH_REMINDER_EVENT not in [e[0] for e in events]


# --- the stopped session's own summary (decision 0110) ------------------------------------


SUMMARY = "Read: BR-01 (cache TTL is 7 days). Found: plan step 2 misses AC-003. Left: AC-004."


def test_a_context_stop_asks_the_session_for_its_summary(tmp_path: Path) -> None:
    from factory.agents.openhands_runner import CONTEXT_SUMMARY_REQUEST

    agent = _agent(
        [_think(0), _think(1), _think(2), _reply(SUMMARY)], [100_000, 300_000, LIMIT, LIMIT]
    )
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.STOPPED and outcome.context_limited
    assert outcome.context_summary == SUMMARY
    assert _calls(agent) == 4  # the three steps, then the one summary call
    llm = agent.llm
    assert isinstance(llm, SizedLLM)
    sent = json.dumps([m.model_dump(mode="json") for m in llm._last_messages], default=str)
    assert CONTEXT_SUMMARY_REQUEST[:40] in sent and "step 2" in sent  # whole history


def test_a_failed_summary_call_leaves_no_summary(tmp_path: Path) -> None:
    # No scripted reply is left for the summary call: the TestLLM raises.
    agent = _agent([_think(0), _think(1), _think(2)], [100_000, 300_000, LIMIT])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.context_limited and outcome.context_summary is None


def test_a_session_under_the_limit_writes_no_summary(tmp_path: Path) -> None:
    agent = _agent([_think(0), _finish(1)], [1, 2])
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.context_summary is None and _calls(agent) == 2


def test_the_summary_reaches_the_fresh_sessions_bundle(
    config: FactoryConfig, index: SpecIndex
) -> None:
    from factory.rpi.nodes import CONTEXT_SUMMARY_KEY

    stopped = ctx_stop().model_copy(update={"context_summary": SUMMARY})
    run = Run(config, index, scripts(research=[stopped, done(NOTE)]))
    assert run.start()["status"] == "done"
    first, second = run.bundles(R)
    assert _previous(first) is None
    previous = _previous(second)
    assert previous is not None and previous[CONTEXT_SUMMARY_KEY] == SUMMARY


def test_with_no_cap_the_step_restarts_until_it_is_done(
    tmp_path: Path, pack: Path, index: SpecIndex
) -> None:
    run = Run(
        chain_config(tmp_path, pack, context_restarts=None),
        index,
        scripts(research=[ctx_stop(), ctx_stop(), ctx_stop(), ctx_stop(), done(NOTE)]),
    )
    final = run.start()
    assert final["status"] == "done" and not run.requests
    assert [c.role for c in run.fake.calls][:5] == [R] * 5
    assert run.kinds().count(CONTEXT_RESTART_EVENT) == 4


def test_the_summary_uses_the_conversations_own_agent() -> None:
    # FT-01 run 6: in the container the agent passed to run_agent was not the initialized
    # one ("Agent not initialized"); the conversation's own agent holds the tools map.
    from types import SimpleNamespace

    from factory.agents.openhands_runner import summarize_context

    class Uninitialized:
        @property
        def tools_map(self) -> dict[str, Any]:
            raise RuntimeError("Agent not initialized; call _initialize() before use")

    seen: dict[str, Any] = {}

    def completion(messages: list[Message], **kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(
            message=Message(role="assistant", content=[TextContent(text=SUMMARY)])
        )

    live = SimpleNamespace(llm=SimpleNamespace(completion=completion), tools_map={})
    conversation = SimpleNamespace(state=SimpleNamespace(events=[]), agent=live)
    assert summarize_context(conversation, Uninitialized()) == SUMMARY  # type: ignore[arg-type]
    assert "tools" not in seen  # one plain-text user message, no tool history


def test_the_transcript_is_plain_text_with_long_parts_cut() -> None:
    from factory.agents.openhands_runner import TRANSCRIPT_PART_MAX_CHARS, session_transcript

    big = "x" * (TRANSCRIPT_PART_MAX_CHARS + 500)
    messages = [
        Message(role="user", content=[TextContent(text="Review the plan.")]),
        _call(0, "get_section", {"file": "06-technical-design.md"}),
        Message(
            role="tool", name="get_section", tool_call_id="c0", content=[TextContent(text=big)]
        ),
    ]
    text = session_transcript(messages)
    assert "## user\nReview the plan." in text
    assert "## assistant calls get_section" in text and "06-technical-design.md" in text
    assert "## tool result (get_section)" in text and "[... 500 more characters]" in text
    assert big not in text
