"""Build and compile the run graph (brief §3, §7.1).

Code decides every next step: each node is followed by a conditional edge whose route
function reads only the run's ``status`` and ``reopened`` fields. A model never chooses
the path.

Routing rules (decision 0023):

- A run whose status is ``stopped``, ``failed``, or ``done`` ends the graph after the
  current node. ``stopped`` covers an escalation waiting for an answer and a no-go that
  ends the run; answering an escalation and resuming is E2's work.
- After ``staging``, stories listed in ``reopened`` send the run back to ``tests``: a
  failed hidden scenario rebuilds its story's tests first (decision 0137).
- After ``evidence_gate``, stories listed in ``reopened`` send the run back to ``build`` (a
  no-go that reopens stories).
- After ``verify_merge``, one story at a time (decision 0093,
  :mod:`factory.graph.story_order`): a ready story that has not had stage 4 yet sends the
  run back to ``tests``; every story ``done`` (or none) moves on to ``staging``; otherwise
  (the active story waits for the owner, or every other story is blocked by an
  escalated one) the graph ends with the run still ``running``, and the run resumes
  with ``Command(goto="build")`` once the owner has answered.
- Otherwise the run moves to the next stage. ``close`` always ends the graph.

The RPI chain of one task (§7.15) is its own graph, :func:`build_rpi_graph`: each node
names the next step in code, and the router follows it only along :data:`RPI_ROUTES`
(decision 0034). Any step may hand the task to the ``escalate`` node instead: when
:func:`~factory.escalation.stop_codes.should_escalate` is true the router goes there
before anything else, and ``escalate`` always ends the chain (decision 0044).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from factory.escalation.stop_codes import should_escalate
from factory.graph.nodes import NODES, Node
from factory.graph.state import STAGES, RunState, Stage
from factory.graph.story_order import active_story, all_stories_done, story_started
from factory.rpi.nodes import RPI_NODES, RPI_STEPS, RpiNode, RpiState, RpiStep

Route = Stage | Literal["__end__"]

_HALTED: frozenset[str] = frozenset({"stopped", "failed", "done"})
#: Where ``reopened`` stories send the run, by the stage that reopened them.
_REOPEN_FROM: Mapping[Stage, Stage] = {"staging": "tests", "evidence_gate": "build"}


def next_stage(after: Stage, state: RunState) -> Route:
    """The route out of stage ``after``, given the state that stage left behind."""
    if after == "close" or state["status"] in _HALTED:
        return cast(Route, END)
    if after in _REOPEN_FROM and state["reopened"]:
        return _REOPEN_FROM[after]
    if after == "verify_merge":
        return _after_merge(state)
    return STAGES[STAGES.index(after) + 1]


def _after_merge(state: RunState) -> Route:
    """The next story's stage 4, staging when all are done, or a pause (decision 0093)."""
    story = active_story(state)
    if story is None:
        return "staging" if all_stories_done(state) else cast(Route, END)
    # Back to stage 4 only after a story was finished: a stage 4 that did not start the
    # active story would otherwise send the run round the loop for ever.
    finished = any(s["status"] == "done" for s in state["stories"].values())
    if finished and not story_started(state["stories"][story]):
        return "tests"
    return cast(Route, END)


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
        targets.append(_REOPEN_FROM[after])
    if after == "verify_merge":
        targets.append("tests")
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


# --- the RPI chain of one task (brief §7.15, decision 0034) --------------------------

#: The steps each RPI node may hand over to. A node's ``next_step`` outside its list is
#: a bug and raises, so a wrong transition can never happen silently.
RPI_ROUTES: dict[RpiStep, tuple[RpiStep, ...]] = {
    "baseline_tests": ("research",),
    "research": ("research", "plan"),
    "plan": ("plan", "plan_structure_check"),
    "plan_structure_check": ("plan", "critique"),
    # ``test_run``: an approved ``already_satisfied`` plan skips implementation (0143).
    "critique": ("critique", "plan", "await_plan_approval", "implement", "test_run"),
    "await_plan_approval": ("plan", "implement", "test_run"),
    # ``plan``: a session the factory was killed in restarts the task's planning (0089).
    "implement": ("implement", "plan", "test_run"),
    "test_run": ("implement", "plan"),
}


def next_rpi_step(after: RpiStep, state: RpiState) -> RpiStep | Literal["__end__"]:
    """The route out of RPI step ``after``: ``escalate``, the node's ``next_step``, or the end.

    A task a step stopped (``escalating``) goes to ``escalate``. The chain ends when the
    task is no longer ``running`` (done, escalated, waiting for the owner, or stopped),
    the node chose ``end``, or ``escalate`` ran.
    """
    if after == "escalate":
        return cast(Literal["__end__"], END)
    if should_escalate(state):
        return "escalate"
    chosen = state["next_step"]
    if state["status"] != "running" or chosen == "end":
        return cast(Literal["__end__"], END)
    if chosen not in RPI_ROUTES[after]:
        raise ValueError(f"RPI step {after} cannot hand over to {chosen}")
    return chosen


def _rpi_router(after: RpiStep) -> Any:
    def route(state: RpiState) -> RpiStep | Literal["__end__"]:
        return next_rpi_step(after, state)

    route.__name__ = f"route_after_{after}"
    return route


def build_rpi_graph(nodes: Mapping[RpiStep, RpiNode]) -> StateGraph[RpiState]:
    """The uncompiled RPI graph for one task; ``nodes`` from ``make_rpi_nodes(ctx)``."""
    if set(nodes) != set(RPI_NODES):
        raise ValueError(f"nodes must name every RPI node: {sorted(RPI_NODES)}")
    graph: StateGraph[RpiState] = StateGraph(RpiState)
    for step in RPI_NODES:
        graph.add_node(step, nodes[step])
    graph.add_edge(START, "baseline_tests")
    for step in RPI_STEPS:
        targets = [*RPI_ROUTES[step], "escalate", END]
        graph.add_conditional_edges(step, _rpi_router(step), targets)
    graph.add_conditional_edges("escalate", _rpi_router("escalate"), [END])
    return graph


def compile_rpi_graph(
    nodes: Mapping[RpiStep, RpiNode], checkpointer: Checkpointer = None
) -> CompiledStateGraph[RpiState, None, RpiState, RpiState]:
    """Compile one task's RPI graph, with an optional checkpointer."""
    return build_rpi_graph(nodes).compile(checkpointer=checkpointer)
