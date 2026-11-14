"""PostgreSQL checkpointer and resume (E1-S1-T2, brief §7.1, decision 0024).

The database tests are opt-in: set ``FACTORY_TEST_DATABASE_URL`` to a PostgreSQL database.
They create the checkpointer's own tables if missing (``checkpoints``, ``checkpoint_*``),
use a fresh run ID per test, and delete those runs' checkpoints afterwards. They never
touch the factory's tables.

The kill test runs the graph in a child process (``checkpoint_worker.py``), kills it hard
while node 3 runs, and resumes in a new process, so nothing in memory survives the kill.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from factory.graph.builder import compile_graph
from factory.graph.checkpointer import (
    checkpoint_conninfo,
    open_checkpointer,
    run_async,
    run_config,
    run_graph,
    saved_state,
)
from factory.graph.nodes import NODES, Node, StageUpdate
from factory.graph.state import STAGES, RunState, Stage

TEST_URL_ENV_VAR = "FACTORY_TEST_DATABASE_URL"
WORKER = Path(__file__).with_name("checkpoint_worker.py")
KILL_STAGE: Stage = STAGES[3]  # node 3; nodes 0..2 have completed when it starts
WAIT_SECONDS = 60.0

needs_db = pytest.mark.skipif(
    not os.environ.get(TEST_URL_ENV_VAR), reason=f"{TEST_URL_ENV_VAR} not set"
)


# --- pure helpers (no database) -----------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+psycopg://u:p@localhost:5432/db", "postgresql://u:p@localhost:5432/db"),
        ("postgresql://u:p@localhost/db", "postgresql://u:p@localhost/db"),
        ("postgres://u@h/db?sslmode=disable", "postgresql://u@h/db?sslmode=disable"),
    ],
)
def test_checkpoint_conninfo_strips_driver(url: str, expected: str) -> None:
    assert checkpoint_conninfo(url) == expected
    assert checkpoint_conninfo(SecretStr(url)) == expected


@pytest.mark.parametrize("url", ["sqlite:///x.db", "mysql+pymysql://u@h/db", "localhost/db", ""])
def test_checkpoint_conninfo_rejects_other_databases(url: str) -> None:
    with pytest.raises(ValueError, match="PostgreSQL"):
        checkpoint_conninfo(url)


def test_run_config_uses_run_id_as_thread() -> None:
    assert run_config("run-1") == {"configurable": {"thread_id": "run-1"}}
    with pytest.raises(ValueError):
        run_config("")


# --- database tests -----------------------------------------------------------------------


@pytest.fixture
def db_url() -> Iterator[str]:
    url = os.environ[TEST_URL_ENV_VAR]
    yield url


@pytest.fixture
def run_ids(db_url: str) -> Iterator[list[str]]:
    """Run IDs a test uses; their checkpoints are deleted afterwards."""
    ids: list[str] = []
    yield ids

    async def cleanup() -> None:
        async with open_checkpointer(db_url) as saver:
            for run_id in ids:
                await saver.adelete_thread(run_id)

    run_async(cleanup())


def _new_run_id(run_ids: list[str]) -> str:
    run_id = f"test-checkpointer-{uuid.uuid4()}"
    run_ids.append(run_id)
    return run_id


def _recording_nodes(entries: list[Stage], fail_once: Stage | None = None) -> dict[Stage, Node]:
    """Stub nodes that record each entry; ``fail_once`` raises the first time it runs."""
    failed: set[Stage] = set()

    def wrap(stage: Stage) -> Node:
        inner = NODES[stage]

        def node(state: RunState) -> StageUpdate:
            entries.append(stage)
            if stage == fail_once and stage not in failed:
                failed.add(stage)
                raise RuntimeError(f"simulated crash in {stage}")
            return inner(state)

        node.__name__ = stage
        return node

    return {stage: wrap(stage) for stage in STAGES}


def _without_run_id(state: RunState) -> dict[str, object]:
    return {k: v for k, v in state.items() if k != "run_id"}


async def _uninterrupted_state(db_url: str, run_id: str) -> RunState:
    async with open_checkpointer(db_url) as saver:
        return await run_graph(compile_graph(saver), run_id)


def _start_worker(
    run_id: str, entries: Path, block_stage: str | None = None
) -> subprocess.Popen[str]:
    args = [sys.executable, str(WORKER), run_id, str(entries)]
    if block_stage is not None:
        args.append(block_stage)
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _read_entries(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


@needs_db
def test_killed_after_node_2_resumes_from_node_3(
    db_url: str, run_ids: list[str], tmp_path: Path
) -> None:
    run_id = _new_run_id(run_ids)
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"

    # First process: blocks inside node 3, then is killed hard.
    proc = _start_worker(run_id, first, block_stage=KILL_STAGE)
    try:
        deadline = time.monotonic() + WAIT_SECONDS
        while KILL_STAGE not in _read_entries(first):
            if proc.poll() is not None:
                _, err = proc.communicate()
                pytest.fail(f"worker exited early ({proc.returncode}):\n{err}")
            if time.monotonic() > deadline:
                pytest.fail(f"worker did not reach {KILL_STAGE} in {WAIT_SECONDS}s")
            time.sleep(0.05)
    finally:
        proc.kill()
        proc.communicate()
    assert proc.returncode != 0
    assert _read_entries(first) == list(STAGES[:4])

    # The last checkpoint is the one after node 2, with node 3 next.
    async def inspect() -> tuple[tuple[str, ...], RunState]:
        async with open_checkpointer(db_url) as saver:
            graph = compile_graph(saver)
            snapshot = await graph.aget_state(run_config(run_id))
            return tuple(snapshot.next), await saved_state(graph, run_id)

    pending, at_kill = run_async(inspect())
    assert pending == (KILL_STAGE,)
    assert at_kill["stage"] == STAGES[2]

    # Restart in a new process: resumes at node 3, not node 0.
    restart = subprocess.run(
        [sys.executable, str(WORKER), run_id, str(second)],
        capture_output=True,
        text=True,
        timeout=WAIT_SECONDS,
        check=False,
    )
    assert restart.returncode == 0, restart.stderr
    assert "finished at close" in restart.stdout
    assert _read_entries(second) == list(STAGES[3:])

    # Rerunning the interrupted node changed nothing: same end state as a clean run.
    resumed = run_async(_saved(db_url, run_id))
    clean = run_async(_uninterrupted_state(db_url, _new_run_id(run_ids)))
    assert resumed["run_id"] == run_id
    assert _without_run_id(resumed) == _without_run_id(clean)


async def _saved(db_url: str, run_id: str) -> RunState:
    async with open_checkpointer(db_url) as saver:
        return await saved_state(compile_graph(saver), run_id)


@needs_db
def test_node_error_resumes_at_the_failed_node(db_url: str, run_ids: list[str]) -> None:
    run_id = _new_run_id(run_ids)
    entries: list[Stage] = []
    failing: Stage = "tests"

    async def scenario() -> RunState:
        async with open_checkpointer(db_url) as saver:
            graph = compile_graph(saver, _recording_nodes(entries, fail_once=failing))
            with pytest.raises(RuntimeError, match="simulated crash"):
                await run_graph(graph, run_id)
            snapshot = await graph.aget_state(run_config(run_id))
            assert tuple(snapshot.next) == (failing,)
            return await run_graph(graph, run_id)

    final = run_async(scenario())
    cut = STAGES.index(failing)
    assert entries == [*STAGES[: cut + 1], *STAGES[cut:]]
    assert final["stage"] == "close"


@needs_db
def test_rerunning_a_completed_run_is_a_no_op(db_url: str, run_ids: list[str]) -> None:
    run_id = _new_run_id(run_ids)
    entries: list[Stage] = []

    async def scenario() -> tuple[RunState, int, RunState, int]:
        async with open_checkpointer(db_url) as saver:
            graph = compile_graph(saver, _recording_nodes(entries))
            first = await run_graph(graph, run_id)
            count = len([c async for c in saver.alist(run_config(run_id))])
            again = await run_graph(graph, run_id)
            count_again = len([c async for c in saver.alist(run_config(run_id))])
            return first, count, again, count_again

    first, count, again, count_again = run_async(scenario())
    assert entries == list(STAGES)  # the second call ran no node
    assert again == first
    assert count_again == count
    # One checkpoint for the input, one for the start, then one per node.
    assert count == len(STAGES) + 2


@needs_db
def test_setup_is_safe_to_repeat(db_url: str) -> None:
    async def twice() -> None:
        for _ in range(2):
            async with open_checkpointer(db_url) as saver:
                assert await saver.aget_tuple(run_config(f"absent-{uuid.uuid4()}")) is None

    run_async(twice())
