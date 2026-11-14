"""Child process for the checkpointer kill-and-resume test (E1-S1-T2).

Usage: ``python checkpoint_worker.py <run_id> <entries_file> [<block_stage>]``, with the
database URL in ``FACTORY_TEST_DATABASE_URL``.

Runs (or resumes) the stub graph with a PostgreSQL checkpointer. Every node appends its
stage name to ``entries_file`` on entry. If ``block_stage`` is given, that node records
its entry and then waits forever, so the test can kill the process while it runs.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from factory.graph.builder import compile_graph
from factory.graph.checkpointer import open_checkpointer, run_async, run_graph
from factory.graph.nodes import NODES, Node, StageUpdate
from factory.graph.state import RunState, Stage


def _recording(stage: Stage, entries: Path, block: bool) -> Node:
    inner = NODES[stage]

    def node(state: RunState) -> StageUpdate:
        with entries.open("a", encoding="utf-8") as fh:
            fh.write(stage + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        while block:
            time.sleep(0.05)
        return inner(state)

    node.__name__ = stage
    return node


async def _main(run_id: str, entries: Path, block_stage: str | None) -> None:
    nodes = {stage: _recording(stage, entries, stage == block_stage) for stage in NODES}
    async with open_checkpointer(os.environ["FACTORY_TEST_DATABASE_URL"]) as saver:
        state = await run_graph(compile_graph(saver, nodes), run_id)
    print(f"finished at {state['stage']}", flush=True)


if __name__ == "__main__":
    run_async(_main(sys.argv[1], Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None))
