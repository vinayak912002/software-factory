# 0024 · PostgreSQL checkpointer API and resume rules

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them)
- Brief sections: 4, 7.1
- Builds on: decisions 0015, 0023
- Task: E1-S1-T2

## Context

E1-S1-T2 makes the run graph save a checkpoint to PostgreSQL after every node and resume from the last one. Brief rule 4 requires confirming the library API against the installed version, which is `langgraph-checkpoint-postgres` 3.2.0 (with `langgraph` 1.2.21, `langgraph-checkpoint` 4.3.1, `psycopg` 3.3.9, `psycopg-pool` 3.3.3).

## API confirmed from the installed source

Source: `.venv/Lib/site-packages/langgraph/checkpoint/postgres/{aio,base,_ainternal}.py`.

- `AsyncPostgresSaver(conn, pipe=None, serde=None)` takes an `AsyncConnection[DictRow]` or an `AsyncConnectionPool`. The constructor calls `asyncio.get_running_loop()`, so it must be built inside a running loop.
- `AsyncPostgresSaver.from_conn_string(conn_string, *, pipeline=False, serde=None)` is an async context manager. It opens one `AsyncConnection` with `autocommit=True, prepare_threshold=0, row_factory=dict_row`. The string goes straight to psycopg, so it must be a libpq URL (`postgresql://…`), not SQLAlchemy's `postgresql+psycopg://…`.
- `setup()` must be called before first use. It creates `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs` and `checkpoint_writes` in the connection's schema, then runs any migrations newer than the highest version recorded. It uses `CREATE INDEX CONCURRENTLY`, which needs autocommit (given by `from_conn_string`). It is safe to repeat.
- Async methods are `aget_tuple`, `alist`, `aput`, `aput_writes`, `adelete_thread(thread_id)` and `aprune`. The sync methods only work from a thread other than the loop's, so the factory uses the async API with `graph.ainvoke` / `graph.aget_state`.
- The checkpoint key is `config["configurable"]["thread_id"]`.
- `langgraph.types.Durability` is `"sync" | "async" | "exit"`. `"sync"` writes the checkpoint before the next step starts.
- Checked on this machine: psycopg's async mode raises `InterfaceError: Psycopg cannot use the 'ProactorEventLoop'…` on Windows' default event loop. `asyncio.run(…, loop_factory=asyncio.SelectorEventLoop)` works.

## Decisions

1. **Module:** `factory.graph.checkpointer` has these functions:
   - `checkpoint_conninfo(url)` turns `postgresql+<driver>://` or `postgres://` into `postgresql://`. Any other database type raises `ValueError`.
   - `run_config(run_id)` gives `{"configurable": {"thread_id": run_id}}`, so a run's thread is its run ID.
   - `open_checkpointer(url=None)` is an async context manager. It defaults to `DATABASE_URL` via `factory.db.session.database_url()`, and calls `setup()` every time it opens.
   - `run_graph(graph, run_id)` starts or resumes a run.
   - `saved_state(graph, run_id)` gives the last checkpoint's state, checked with `validate_run_state`.
   - `run_async(coro)` runs a coroutine on a `SelectorEventLoop`, on every platform.
2. **Same database, own tables:** the checkpoint tables live in the factory database next to the factory's tables (decision 0015's Windows service). They are created by `setup()`, not by Alembic. `factory.db.env.include_object` already ignores them: `alembic check` with them present prints "No new upgrade operations detected."
3. **Durability `"sync"`:** every run uses `durability="sync"`, so a kill can lose at most the node that was running. LangGraph's default saves in the background while the next node runs. The extra wait is tiny next to agent sessions that last minutes.
4. **`run_graph` rules:**
   - With no checkpoint, the run starts from `new_run_state(run_id)`.
   - With a checkpoint whose `next` is not empty, the run continues with `ainvoke(None)`. An interrupted node reruns from its start.
   - With a checkpoint and nothing left to run, it runs nothing and returns the saved state. This is the repeat-safe no-op.
   - A run that halted on `stopped` is "finished" to `run_graph`. Answering an escalation and continuing is E2's work.
5. **Test hook:** `build_graph` / `compile_graph` take an optional `nodes` mapping. It must name exactly the eleven stages. Tests use it to wrap the stubs with entry recorders. The edges are unchanged.

## Consequences

- Real nodes must stay safe to repeat (brief §7.1). The tests show a rerun stub changes nothing, but each real node must check its own side effects.
- The kill test (`tests/integration/test_checkpointer.py`) is opt-in through `FACTORY_TEST_DATABASE_URL`, like the migration test. It creates the checkpoint tables if they are missing, and deletes only its own threads.
