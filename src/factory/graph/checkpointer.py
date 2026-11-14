"""PostgreSQL checkpointer for the run graph (brief §4, §7.1; decision 0024).

The graph saves a checkpoint to PostgreSQL after every node, keyed by the run ID as
LangGraph's ``thread_id``. When a run is interrupted (the process is killed, or a node
raises), :func:`run_graph` on the same run ID continues from the last saved checkpoint: the
completed nodes are not run again, and the interrupted node reruns from its start, which
is why every node must be safe to repeat (brief §7.1).

Facts from the installed ``langgraph-checkpoint-postgres`` 3.2.0 source (decision 0024):

- :class:`AsyncPostgresSaver` connects with psycopg 3 using a libpq connection string, so
  the SQLAlchemy driver suffix in ``DATABASE_URL`` (``postgresql+psycopg://``) is removed.
- :meth:`AsyncPostgresSaver.setup` creates and migrates its own tables (``checkpoints``,
  ``checkpoint_blobs``, ``checkpoint_writes``, ``checkpoint_migrations``) in the factory
  database. It is safe to repeat. Alembic ignores these tables (``factory.db.env``).
- psycopg's async mode refuses Windows' default ``ProactorEventLoop``, so
  :func:`run_async` always runs on a ``SelectorEventLoop``.

Runs use ``durability="sync"``: a node's checkpoint is committed before the next node
starts, so a kill at any moment loses at most the node that was running.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine, Mapping
from contextlib import asynccontextmanager
from typing import Any, Final

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Durability
from pydantic import SecretStr

from factory.db.session import database_url as default_database_url
from factory.graph.state import RunState, new_run_state, validate_run_state

DURABILITY: Final[Durability] = "sync"
"""Commit each node's checkpoint before the next node starts."""

_POSTGRES_SCHEMES: Final = ("postgresql", "postgres")

RunGraph = CompiledStateGraph[RunState, None, RunState, RunState]


def checkpoint_conninfo(database_url: str | SecretStr) -> str:
    """The libpq connection string for ``database_url``.

    ``postgresql+psycopg://u:p@host/db`` becomes ``postgresql://u:p@host/db``. Any other
    database type raises :class:`ValueError`, because the checkpointer is PostgreSQL only.
    """
    url = database_url.get_secret_value() if isinstance(database_url, SecretStr) else database_url
    scheme, sep, rest = url.partition("://")
    dialect, _, _driver = scheme.partition("+")
    if not sep or dialect not in _POSTGRES_SCHEMES:
        raise ValueError(
            f"checkpointer needs a PostgreSQL DATABASE_URL, got scheme {scheme or '(none)'!r}"
        )
    return f"postgresql://{rest}"


def run_config(run_id: str) -> RunnableConfig:
    """The LangGraph config for a run: its checkpoint thread is the run ID."""
    if not run_id:
        raise ValueError("run_id must not be empty")
    return {"configurable": {"thread_id": run_id}}


@asynccontextmanager
async def open_checkpointer(
    database_url: str | SecretStr | None = None,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a PostgreSQL checkpointer and make sure its tables exist.

    ``database_url`` defaults to ``DATABASE_URL`` (environment, else ``./.env``). Runs on
    the event loop from :func:`run_async`.
    """
    url = default_database_url() if database_url is None else database_url
    async with AsyncPostgresSaver.from_conn_string(checkpoint_conninfo(url)) as saver:
        await saver.setup()
        yield saver


async def run_graph(graph: RunGraph, run_id: str) -> RunState:
    """Start run ``run_id``, or resume it from its last checkpoint, and return its state.

    - No checkpoint yet: start from :func:`~factory.graph.state.new_run_state`.
    - A checkpoint with nodes still to run: continue from there. An interrupted node
      reruns from its start; completed nodes do not run again.
    - A run that already ended: run nothing and return the saved state.
    """
    config = run_config(run_id)
    snapshot = await graph.aget_state(config)
    if not snapshot.values:
        await graph.ainvoke(new_run_state(run_id), config, durability=DURABILITY)
    elif snapshot.next:
        await graph.ainvoke(None, config, durability=DURABILITY)
    return await saved_state(graph, run_id)


async def saved_state(graph: RunGraph, run_id: str) -> RunState:
    """The run's state at its last checkpoint, checked against :class:`RunState`."""
    snapshot = await graph.aget_state(run_config(run_id))
    values: Mapping[str, Any] = snapshot.values
    return validate_run_state(dict(values))


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run ``coro`` to completion on an event loop psycopg's async mode accepts."""
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)
