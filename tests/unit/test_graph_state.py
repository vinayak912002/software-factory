"""Tests for the run state, stub nodes, and graph routing (brief §3, §7.1)."""

from __future__ import annotations

import enum
import itertools
import logging
from typing import Any, cast, get_args

import pytest
from langgraph.errors import GraphRecursionError
from langgraph.graph import END
from pydantic import ValidationError

from factory.db.models import (
    EscalationKind,
    EscalationStatus,
    Risk,
    RunStatus,
    StopCode,
    StoryStatus,
    TaskStatus,
)
from factory.graph.builder import build_graph, compile_graph, next_stage
from factory.graph.nodes import NODES
from factory.graph.state import (
    STAGES,
    EscalationKindValue,
    EscalationStatusValue,
    RiskValue,
    RunState,
    RunStatusValue,
    Stage,
    StopCodeValue,
    StoryStatusValue,
    TaskStatusValue,
    merge_by_key,
    new_run_state,
    validate_run_state,
)
from factory.graph.story_order import active_story, story_blockers, story_ready

RUN_ID = "0b6c9a52-6f0e-4d7e-9d38-6a1f3f0c2d11"


def _populated() -> dict[str, Any]:
    state: dict[str, Any] = dict(new_run_state(RUN_ID))
    state["stories"] = {
        "TLDR-2": {"jira_key": "TLDR-2", "status": "in_progress", "task_keys": ["TLDR-5"]}
    }
    state["tasks"] = {
        "TLDR-5": {
            "jira_key": "TLDR-5",
            "story_key": "TLDR-2",
            "status": "escalated",
            "risk": "high",
            "depends_on": [],
            "attempts": 2,
            "commit_sha": "bf3fe87",
        }
    }
    state["escalations"] = {
        "e1": {
            "id": "e1",
            "kind": "escalation",
            "status": "open",
            "stop_code": "STUCK-MISSING-INFO",
            "task_key": "TLDR-5",
        }
    }
    state["costs"] = {"total_usd": 0.42, "by_role": {"planner": 0.42}}
    return state


def _with(**changes: Any) -> RunState:
    state = new_run_state(RUN_ID)
    state.update(changes)  # type: ignore[typeddict-item]
    return state


# --- State shape and types ---------------------------------------------------------


@pytest.mark.parametrize(
    ("literal", "db_enum"),
    [
        (RunStatusValue, RunStatus),
        (StoryStatusValue, StoryStatus),
        (TaskStatusValue, TaskStatus),
        (RiskValue, Risk),
        (StopCodeValue, StopCode),
        (EscalationKindValue, EscalationKind),
        (EscalationStatusValue, EscalationStatus),
    ],
)
def test_state_values_match_db_enums(literal: Any, db_enum: type[enum.StrEnum]) -> None:
    assert set(get_args(literal)) == {member.value for member in db_enum}


def test_eleven_stages_in_brief_order() -> None:
    assert get_args(Stage) == STAGES
    assert len(STAGES) == 11
    assert STAGES[0] == "trigger"
    assert STAGES[5] == "build"
    assert STAGES[10] == "close"


def test_run_state_fields() -> None:
    assert set(RunState.__annotations__) == {
        "run_id",
        "stage",
        "status",
        "stories",
        "tasks",
        "escalations",
        "costs",
        "reopened",
    }


def test_new_run_state_is_valid_and_empty() -> None:
    state = validate_run_state(new_run_state(RUN_ID))
    assert state["stage"] == "trigger"
    assert state["status"] == "pending"
    assert state["stories"] == state["tasks"] == state["escalations"] == {}
    assert state["costs"] == {"total_usd": 0.0, "by_role": {}}
    assert state["reopened"] == []


def test_populated_state_is_valid() -> None:
    state = validate_run_state(_populated())
    assert state["tasks"]["TLDR-5"]["attempts"] == 2
    assert state["escalations"]["e1"]["stop_code"] == "STUCK-MISSING-INFO"


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("status",), "paused"),
        (("stage",), "deploy"),
        (("run_id",), 7),
        (("tasks", "TLDR-5", "attempts"), "2"),
        (("tasks", "TLDR-5", "risk"), "critical"),
        (("tasks", "TLDR-5", "status"), "blocked"),
        (("stories", "TLDR-2", "task_keys"), "TLDR-5"),
        (("escalations", "e1", "stop_code"), "STUCK-OTHER"),
        (("costs", "total_usd"), "0.42"),
        (("reopened",), "TLDR-2"),
    ],
)
def test_wrong_types_are_rejected(path: tuple[str, ...], bad: object) -> None:
    state = _populated()
    target = state
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = bad
    with pytest.raises(ValidationError):
        validate_run_state(state)


def test_missing_field_is_rejected() -> None:
    state = _populated()
    del state["costs"]
    with pytest.raises(ValidationError):
        validate_run_state(state)


def test_merge_by_key_replaces_by_key_and_is_repeatable() -> None:
    left = {"a": 1, "b": 2}
    update = {"b": 3, "c": 4}
    merged = merge_by_key(left, update)
    assert merged == {"a": 1, "b": 3, "c": 4}
    assert merge_by_key(merged, update) == merged
    assert left == {"a": 1, "b": 2}


def test_graph_uses_merge_reducer_for_plan_and_escalations() -> None:
    channels = build_graph().channels
    for key in ("stories", "tasks", "escalations"):
        assert type(channels[key]).__name__ == "BinaryOperatorAggregate"
    for key in ("run_id", "stage", "status", "costs", "reopened"):
        assert type(channels[key]).__name__ == "LastValue"


# --- Stub nodes --------------------------------------------------------------------


def test_one_node_per_stage() -> None:
    assert tuple(NODES) == STAGES


@pytest.mark.parametrize("stage", STAGES)
def test_stub_records_stage_only_and_logs(stage: Stage, caplog: pytest.LogCaptureFixture) -> None:
    state = _with(status="running")
    with caplog.at_level(logging.INFO, logger="factory.graph.nodes"):
        first = NODES[stage](state)
        second = NODES[stage](state)
    assert first == second == {"stage": stage}
    assert f"run {RUN_ID}: entering stage {stage}" in caplog.text


# --- Routing -----------------------------------------------------------------------


@pytest.mark.parametrize("index", range(10))
def test_running_run_moves_to_next_stage(index: int) -> None:
    assert next_stage(STAGES[index], _with(status="running")) == STAGES[index + 1]


def test_pending_run_moves_on_from_trigger() -> None:
    assert next_stage("trigger", _with(status="pending")) == "readiness"


def test_close_always_ends() -> None:
    assert next_stage("close", _with(status="running")) == END


@pytest.mark.parametrize("status", ["stopped", "failed", "done"])
@pytest.mark.parametrize("stage", STAGES)
def test_halted_run_ends_after_any_stage(status: str, stage: Stage) -> None:
    assert next_stage(stage, _with(status=status, reopened=["TLDR-2"])) == END


@pytest.mark.parametrize(("stage", "target"), [("staging", "tests"), ("evidence_gate", "build")])
def test_reopened_stories_go_back(stage: Stage, target: Stage) -> None:
    """A failed hidden scenario rebuilds its story's tests first (decision 0137); a no-go
    reopen goes back to build (decision 0091)."""
    assert next_stage(stage, _with(status="running", reopened=["TLDR-2"])) == target


@pytest.mark.parametrize("stage", [s for s in STAGES if s not in ("staging", "evidence_gate")])
def test_reopened_is_ignored_elsewhere(stage: Stage) -> None:
    expected = END if stage == "close" else STAGES[STAGES.index(stage) + 1]
    assert next_stage(stage, _with(status="running", reopened=["TLDR-2"])) == expected


# --- Compiled graph ----------------------------------------------------------------


def test_graph_compiles_with_expected_edges() -> None:
    drawn = compile_graph().get_graph()
    assert set(drawn.nodes) == {"__start__", "__end__", *STAGES}
    edges = {(e.source, e.target) for e in drawn.edges}
    assert ("__start__", "trigger") in edges
    for before, after in itertools.pairwise(STAGES):
        assert (before, after) in edges
        assert (before, "__end__") in edges
    assert ("staging", "tests") in edges
    assert ("evidence_gate", "build") in edges
    assert ("close", "__end__") in edges


def _visited(state: RunState, **kwargs: Any) -> list[str]:
    graph = compile_graph()
    return [next(iter(u)) for u in graph.stream(state, stream_mode="updates", **kwargs)]


def test_running_run_visits_every_stage_in_order() -> None:
    assert _visited(_with(status="running")) == list(STAGES)


def test_invoke_returns_state_at_close_with_plan_untouched() -> None:
    start = _populated()
    start["status"] = "running"
    start["stories"]["TLDR-2"]["status"] = "done"
    out = compile_graph().invoke(start)
    assert out["stage"] == "close"
    assert out["tasks"] == start["tasks"]
    assert out["escalations"] == start["escalations"]
    validate_run_state(out)


def test_a_story_not_done_pauses_the_run_after_verify_merge() -> None:
    """Decision 0093: half-built stories never reach staging; the run waits."""
    start = _populated()
    start["status"] = "running"
    out = compile_graph().invoke(start)
    assert out["stage"] == "verify_merge"
    assert out["status"] == "running"
    validate_run_state(out)


# --- One story at a time (decision 0093) ---------------------------------------------


def _chain(**statuses: str) -> RunState:
    """Stories S-1 → S-2 → S-3, one task each, each task blocked by the one before."""
    state = _with(status="running")
    keys = ["S-1", "S-2", "S-3"]
    for i, key in enumerate(keys):
        task = f"T-{i + 1}"
        story: dict[str, Any] = {"jira_key": key, "status": "pending", "task_keys": [task]}
        status = statuses.get(key.replace("-", ""), "pending")
        if status != "pending":
            story["status"] = status
            story["tests_status"] = "locked"
        state["stories"][key] = cast(Any, story)
        state["tasks"][task] = {
            "jira_key": task,
            "story_key": key,
            "status": "done" if status == "done" else "pending",
            "risk": "low",
            "depends_on": [f"T-{i}"] if i else [],
            "attempts": 0,
        }
    return state


def test_first_ready_story_is_active_and_its_dependents_wait() -> None:
    state = _chain()
    assert active_story(state) == "S-1"
    assert story_blockers(state, "S-2") == ["T-1"]
    assert not story_ready(state, "S-2")


def test_a_done_story_lets_the_next_one_start_at_stage_4() -> None:
    state = _chain(S1="done")
    assert active_story(state) == "S-2"
    assert next_stage("verify_merge", state) == "tests"


def test_a_started_story_stays_active_and_pauses_the_run() -> None:
    state = _chain(S1="done", S2="in_progress")
    assert active_story(state) == "S-2"
    assert next_stage("verify_merge", state) == END


def test_all_done_moves_on_to_staging() -> None:
    state = _chain(S1="done", S2="done", S3="done")
    assert active_story(state) is None
    assert next_stage("verify_merge", state) == "staging"


def test_done_tasks_of_an_unmerged_story_do_not_unblock_the_next() -> None:
    # FT-01 run 8: S-1's tasks were done but its merge gate escalated; S-2 must wait
    # until S-1 is merged, or its worktree branches from a default branch without S-1.
    for status in ("escalated", "ready", "in_progress"):
        state = _chain(S1=status)
        state["tasks"]["T-1"]["status"] = "done"
        assert not story_ready(state, "S-2"), status
        assert active_story(state) == "S-1"  # a started story keeps its place (0125)


def test_stories_blocked_by_an_escalated_one_end_the_graph() -> None:
    state = _chain(S1="escalated")
    assert active_story(state) == "S-1"  # it waits for the owner (decision 0125)
    assert next_stage("verify_merge", state) == END


def test_an_escalated_story_is_not_overtaken_by_a_ready_one() -> None:
    # FT-01 run 8 (#33): TLDR-9 escalated in stage 4, and TLDR-18, ready since its
    # blockers had merged, started stage 5 with no tests. The started story keeps its
    # place until it is done.
    state = _chain(S1="done", S2="escalated")
    state["tasks"]["T-3"]["depends_on"] = ["T-1"]  # S-3 is ready: S-1 is merged
    assert story_ready(state, "S-3")
    assert active_story(state) == "S-2"
    assert next_stage("verify_merge", state) == END


def test_an_unstarted_escalated_story_does_not_hold_the_place() -> None:
    # A story escalated before stage 4 (a drifted plan, decision 0060) never started.
    state = _chain(S1="done")
    state["stories"]["S-2"]["status"] = "escalated"
    state["tasks"]["T-3"]["depends_on"] = ["T-1"]
    assert active_story(state) == "S-3"


def test_no_story_finished_never_loops_back_to_stage_4() -> None:
    state = _chain()
    assert next_stage("verify_merge", state) == END


def test_verify_merge_can_route_back_to_tests() -> None:
    edges = {(e.source, e.target) for e in compile_graph().get_graph().edges}
    assert ("verify_merge", "tests") in edges


def test_stopped_run_ends_after_first_node() -> None:
    assert _visited(_with(status="stopped")) == ["trigger"]


def test_reopened_run_loops_back_to_tests() -> None:
    visited: list[str] = []
    with pytest.raises(GraphRecursionError):
        for update in compile_graph().stream(
            _with(status="running", reopened=["TLDR-2"]),
            stream_mode="updates",
            config={"recursion_limit": 12},
        ):
            visited.extend(update)
    assert visited[:8] == list(STAGES[:8])
    assert visited[8:11] == ["tests", "build", "verify_merge"]
