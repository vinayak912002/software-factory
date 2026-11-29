"""Turn limits continue; loops get one fresh retry, then escalate (owner, decision 0121).

- **SDK.** A real ``LocalConversation`` on a scripted ``TestLLM``: a session that hits
  ``max_turns`` writes its summary and is ``stopped``/``max_turns``; one the SDK's stuck
  detector ends is ``stopped``/``loop``.
- **Chain.** The real RPI graph with :class:`FakeAgentRunner`: a turn-limit stop is a
  context restart (record and summary in the next bundle, no try used up); a loop gets
  one fresh session with no ``previous_session``, and a second loop escalates
  ``STUCK-LIMIT`` with ``limit: loop``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openhands.sdk.llm import Message
from test_context_limit import (  # noqa: F401 (fixtures)
    config,
    index,
    pack,
    SUMMARY,
    Run,
    _agent,
    _call,
    _previous,
    _reply,
    _request,
    _think,
)
from test_rpi_chain import FAILED, NOTE, PASS, PLAN, done, scripts

from factory.agents.openhands_runner import run_agent, stop_reason
from factory.agents.runner import (
    STOP_LOOP,
    STOP_MAX_TURNS,
    SessionResult,
    continues,
    looped,
)
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.rpi.nodes import (
    CONTEXT_RESTART_EVENT,
    CONTEXT_SUMMARY_KEY,
    LOOP_LIMIT,
    LOOP_RETRY_EVENT,
    RpiState,
    new_rpi_state,
    validate_rpi_state,
)
from factory.spec import SpecIndex

R, P, C = Role.RESEARCHER, Role.PLANNER, Role.CRITIC


def turn_stop(summary: str | None = SUMMARY) -> SessionResult:
    """A session the SDK ended at its tier's ``max_turns``."""
    return SessionResult(
        status=SessionStatus.STOPPED,
        model="fake-model",
        stop_reason=STOP_MAX_TURNS,
        context_summary=summary,
        agent_notes={"summary": "Read BR-01; AC-002 left."},
    )


LOOP = SessionResult(status=SessionStatus.STOPPED, model="fake-model", stop_reason=STOP_LOOP)


# --- SDK ----------------------------------------------------------------------------------


def test_a_turn_limit_stop_writes_the_summary(tmp_path: Path) -> None:
    agent = _agent([_think(0), _think(1), _reply(SUMMARY)], [1, 2, 3])
    outcome = run_agent(_request(max_turns=2), agent, tmp_path)
    assert outcome.status == SessionStatus.STOPPED and not outcome.context_limited
    assert outcome.error_code == "MaxIterationsReached"
    assert stop_reason(outcome) == STOP_MAX_TURNS
    assert outcome.context_summary == SUMMARY


def _same(i: int) -> Message:
    return _call(i, "think", {"thought": "check the cache again"})


def test_the_stuck_detector_ends_the_session_as_a_loop(tmp_path: Path) -> None:
    agent = _agent([_same(i) for i in range(8)], [1] * 8)
    outcome = run_agent(_request(), agent, tmp_path)
    assert outcome.status == SessionStatus.STOPPED and outcome.looped
    assert stop_reason(outcome) == STOP_LOOP
    assert outcome.context_summary is None  # a loop starts clean: no summary call


def test_continues_and_looped() -> None:
    assert continues(turn_stop()) and not looped(turn_stop())
    assert looped(LOOP) and not continues(LOOP)
    assert not continues(FAILED) and not looped(FAILED)


# --- chain --------------------------------------------------------------------------------


def test_a_turn_limit_stop_is_continued_with_its_summary(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[turn_stop(), done(NOTE)]))
    final = run.start()
    assert final["status"] == "done" and not run.requests
    first, second = run.bundles(R)
    assert _previous(first) is None
    previous = _previous(second)
    assert previous is not None and previous[CONTEXT_SUMMARY_KEY] == SUMMARY
    ((_, message, data),) = [e for e in run.events if e[0] == CONTEXT_RESTART_EVENT]
    assert "turn limit" in message and data["stop_reason"] == STOP_MAX_TURNS


def test_turn_limit_stops_use_up_no_tries(config: FactoryConfig, index: SpecIndex) -> None:
    # attempts_per_check is 3: two failed tries plus turn stops is still under it.
    research = [FAILED, turn_stop(), FAILED, turn_stop(), done(NOTE)]
    run = Run(config, index, scripts(research=research))
    assert run.start()["status"] == "done"


def test_with_no_cap_turn_limit_stops_continue_until_done(
    tmp_path: Path, pack: Path, index: SpecIndex
) -> None:
    from test_context_limit import chain_config

    run = Run(
        chain_config(tmp_path, pack, context_restarts=None),
        index,
        scripts(research=[turn_stop()] * 5 + [done(NOTE)]),
    )
    assert run.start()["status"] == "done" and not run.requests


def test_a_loop_gets_one_fresh_retry(config: FactoryConfig, index: SpecIndex) -> None:
    run = Run(config, index, scripts(research=[LOOP, done(NOTE)]))
    final = run.start()
    assert final["status"] == "done" and not run.requests
    assert all(_previous(b) is None for b in run.bundles(R))  # the retry starts clean
    ((_, _, data),) = [e for e in run.events if e[0] == LOOP_RETRY_EVENT]
    assert data["step"] == "research" and data["retry"] == 1


def test_a_second_loop_in_the_step_escalates_stuck_limit(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[LOOP, LOOP]))
    final = run.start()
    assert final["status"] == "escalated" and final["stop_code"] == StopCode.LIMIT.value
    assert final["stop_details"]["limit"] == LOOP_LIMIT
    (request,) = run.requests
    assert request.code == StopCode.LIMIT and "loop" in request.reason
    assert [c.role for c in run.fake.calls] == [R, R]


def test_loop_retries_are_counted_per_step(config: FactoryConfig, index: SpecIndex) -> None:
    run = Run(
        config,
        index,
        scripts(
            research=[LOOP, done(NOTE)],
            plans=[LOOP, done(PLAN)],
            verdicts=[LOOP, done(PASS)],
        ),
    )
    assert run.start()["status"] == "done"
    assert run.kinds().count(LOOP_RETRY_EVENT) == 3


def test_a_loop_uses_up_no_tries(config: FactoryConfig, index: SpecIndex) -> None:
    run = Run(config, index, scripts(research=[FAILED, LOOP, FAILED, done(NOTE)]))
    assert run.start()["status"] == "done"


def test_a_state_saved_before_0121_still_validates() -> None:
    state: dict[str, Any] = dict(new_rpi_state("run", "S-1", "T-1"))
    del state["loop_retries"]
    old: RpiState = validate_rpi_state(state)
    assert "loop_retries" not in old
