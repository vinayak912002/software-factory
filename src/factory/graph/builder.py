"""Build and compile the run graph (brief §3, §7.1).

Code decides every next step: each node is followed by a conditional edge whose route
function reads only the run's ``status`` and ``reopened`` fields. A model never chooses
the path.

Routing rules (decision 0023):

- A run whose status is ``stopped``, ``failed``, or ``done`` ends the graph after the
  current node. ``stopped`` covers an escalation waiting for an answer and a no-go that
  ends the run; answering an escalation and resuming is E2's work.
- After ``staging`` or ``evidence_gate``, stories listed in ``reopened`` send the run back
  to ``build`` (a failed hidden scenario, or a no-go that reopens stories).
- Otherwise the run moves to the next stage. ``close`` always ends the graph.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from factory.graph.nodes import NODES, Node
from factory.graph.state import STAGES, RunState, Stage

Route = Stage | Literal["__end__"]

_HALTED: frozenset[str] = frozenset({"stopped", "failed", "done"})
_REOPEN_FROM: frozenset[Stage] = frozenset({"staging", "evidence_gate"})


def next_stage(after: Stage, state: RunState) -> Route:
    """The route out of stage ``after``, given the state that stage left behind."""
    if after == "close" or state["status"] in _HALTED:
        return cast(Route, END)
    if after in _REOPEN_FROM and state["reopened"]:
        return "build"
    return STAGES[STAGES.index(after) + 1]


def _router(after: Stage) -> Any:
    def route(state: RunState) -> Route:
        return next_stage(after, state)

    route.__name__ = f"route_after_{after}"
    return route


def _destinations(after: Stage) -> list[str]:
    if after == "close":
        return [END]
    targets: list[str] = [STAGES[STAGES.index(after) + 1], END]
    if after in _REOPEN_FROM:
        targets.append("build")
    return targets


def build_graph(nodes: Mapping[Stage, Node] | None = None) -> StateGraph[RunState]:
    """The uncompiled graph: eleven stage nodes and their code-based edges.

    ``nodes`` replaces the stage callables (default :data:`~factory.graph.nodes.NODES`);
    it must name every stage. Tests use it to wrap stubs; the edges never change.
    """
    chosen = NODES if nodes is None else nodes
    if set(chosen) != set(STAGES):
        missing = sorted(set(STAGES) - set(chosen))
        extra = sorted(set(chosen) - set(STAGES))
        raise ValueError(f"nodes must name every stage: missing {missing}, unknown {extra}")
    graph: StateGraph[RunState] = StateGraph(RunState)
    for stage in STAGES:
        graph.add_node(stage, chosen[stage])
    graph.add_edge(START, STAGES[0])
    for stage in STAGES:
        graph.add_conditional_edges(stage, _router(stage), _destinations(stage))
    return graph


def compile_graph(
    checkpointer: Checkpointer = None,
    nodes: Mapping[Stage, Node] | None = None,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    """Compile the run graph, with an optional checkpointer.

    For a durable run, pass the PostgreSQL checkpointer from
    :func:`factory.graph.checkpointer.open_checkpointer`.
    """
    return build_graph(nodes).compile(checkpointer=checkpointer)
