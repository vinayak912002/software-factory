# 0023 · Graph state shape, stub nodes, and routing

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them)
- Brief sections: 3, 7.1, 7.2
- Builds on: decision 0014
- Task: E1-S1-T1

## Context

E1-S1-T1 adds the LangGraph run state, one stub node per stage, and the code-based edges between them (`src/factory/graph/`). Brief rule 4 requires confirming library APIs against the installed version. The plan lets the state be a `TypedDict` or a Pydantic model, and the brief does not fix the field types, the routing between stages, or how parallel updates merge.

## API confirmed (langgraph 1.2.21, read from `.venv/Lib/site-packages/langgraph`)

- `langgraph.graph` exports `StateGraph`, `START` (`"__start__"`), `END` (`"__end__"`) (`graph/__init__.py`, `constants.py`).
- `StateGraph(state_schema, context_schema=None, *, input_schema=None, output_schema=None)` (`graph/state.py:216`). `config_schema`, `input`, `output` keywords are deprecated.
- `add_node(name, action, ...)`; the action must match the `_Node` protocol, `__call__(self, state: NodeInputT)` (`graph/_node.py:22`). The parameter **name** `state` matters to mypy: a positional-only `Callable[[RunState], ...]` does not match, so `nodes.Node` is a `Protocol` with a `state` parameter.
- `add_edge(start_key, end_key)` and `add_conditional_edges(source, path, path_map=None)`; `path_map` may be a list of node names (`graph/state.py:928, 982`). A list is passed so the drawn graph shows only the real destinations.
- `compile(checkpointer=None, *, cache, store, interrupt_before, interrupt_after, debug, name, transformers)` returns `CompiledStateGraph` (`graph/state.py:1177`). `Checkpointer` is `None | bool | BaseCheckpointSaver` (`types.py:110`). With a checkpointer, calls need `config={"configurable": {"thread_id": ...}}` (E1-S1-T2).
- `Annotated[T, reducer]` fields become `BinaryOperatorAggregate` channels; other fields are `LastValue`. This works with `from __future__ import annotations` (checked in a test).
- Checkpoint serialization (`checkpoint/serde/_msgpack.py`): custom Python types (Pydantic models, enums) are rebuilt from their module path on load, and `LANGGRAPH_STRICT_MSGPACK=true` limits that to an allow-list. Plain JSON values need neither.

## Decisions

1. **`RunState` is a `TypedDict` of plain JSON values** (`str`, `int`, `float`, `list`, `dict`), not a Pydantic model and not `StrEnum` members. Checkpoints then hold no custom types, so the strict serializer mode needs no allow-list. Types are checked by mypy, and at boundaries by `validate_run_state()`, which runs a Pydantic `TypeAdapter` in strict mode (no coercion, so `"2"` is refused for an `int`).
2. **Status words are the database enum values** (`RunStatus`, `StoryStatus`, `TaskStatus`, `Risk`, `StopCode`, `EscalationKind`, `EscalationStatus` in `factory.db.models`), as `Literal` types. A test keeps each `Literal` equal to its enum.
3. **Fields** (state stays small, §7.1): `run_id` (the `runs.id` UUID as a string), `stage`, `status`, `stories` and `tasks` (keyed by Jira key; status, risk, dependencies, attempt count, and optional branch, PR URL, commit SHA), `escalations` (keyed by escalation ID; kind, status, optional stop code and task key; the question and answer stay in the database), `costs` (`total_usd` and `by_role` totals; per-session rows stay in `costs`), and `reopened` (story keys sent back to stage 5).
4. **`stories`, `tasks`, and `escalations` merge by key** (`merge_by_key` reducer). A node returns only the entries it changed. Writing the same entry again gives the same result, so a rerun node stays safe to repeat, and parallel stories (E3) can update different keys in one step. The other fields are last-value.
5. **Eleven nodes, one per stage 0 to 10**, named `trigger`, `readiness`, `spec_index`, `jira_import`, `tests`, `build`, `verify_merge`, `staging`, `evidence_gate`, `production`, `close`. The plan says "ten pipeline stages" but lists stages 0 to 10. Each stub logs its entry and returns only `{"stage": <its name>}`. The plan says stubs "return unchanged state"; recording the stage entered is the one change, so the state shows where the run is.
6. **Routing reads only `status` and `reopened`** (`builder.next_stage`):
   - Status `stopped`, `failed`, or `done` ends the graph after the current node. `stopped` covers both an escalation waiting for an answer and a no-go that ends the run. Pausing and resuming are E1-S1-T2 and E2 work.
   - After `staging` or `evidence_gate`, a non-empty `reopened` routes to `build` (§3: a failed hidden scenario reopens stories; a no-go reopens stories or ends the run).
   - Otherwise the run moves to the next stage, including from `pending` at `trigger`. `close` always ends.
   - E4 owns the real gate and may add a field if a no-go needs more than these two signals.

## Consequences

- E1-S1-T2 can pass a PostgreSQL checkpointer to `compile_graph(checkpointer=...)` and use the run ID as the `thread_id`.
- Real stage nodes replace the stubs in `NODES`; their return type will widen from `StageUpdate` to partial `RunState` updates.
