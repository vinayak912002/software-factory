"""Graph nodes for the eleven stages of one cycle (brief §3).

Every node here is a stub: it logs its entry and records the stage it entered, and
changes nothing else. Later tasks replace each stub with the real stage. Each node must
stay safe to repeat, because LangGraph reruns an interrupted node from its start
(brief §7.1); recording the stage is idempotent.
"""

from __future__ import annotations

import logging
from typing import Protocol, TypedDict

from factory.graph.state import STAGES, RunState, Stage

logger = logging.getLogger(__name__)


class StageUpdate(TypedDict):
    """What a stub node returns: only the stage it entered."""

    stage: Stage


class Node(Protocol):
    """A stage node. The parameter is named ``state`` to match LangGraph's node protocol."""

    __name__: str

    def __call__(self, state: RunState) -> StageUpdate: ...


def _stub(stage: Stage) -> Node:
    def node(state: RunState) -> StageUpdate:
        logger.info("run %s: entering stage %s", state["run_id"], stage)
        return {"stage": stage}

    node.__name__ = stage
    node.__qualname__ = stage
    node.__doc__ = f"Stub for stage {STAGES.index(stage)} ({stage}): logs entry only."
    return node


NODES: dict[Stage, Node] = {stage: _stub(stage) for stage in STAGES}
"""One node per stage, in stage order. Node names equal stage names."""
