# 0025 · Agent runner interface and the fake runner

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them)
- Brief sections: 7.6, 7.8, 7.11, 7.16, 11
- Builds on: decisions 0023 (plain-JSON run state)
- Task: E1-S2-T1

## Context

E1-S2-T1 adds the one agent runner interface (brief §11) and a scripted fake. The plan fixes the `run_session` signature and the `SessionResult` field names, but not the field types, what `ModelSpec` is, how the fake knows the attempt number (it is not a parameter), or how "file edits" are returned. No third-party API is used, so there is nothing to confirm against an installed package.

## Decisions

1. **`ModelSpec`** (`factory.agents.runner`) is a frozen Pydantic model: the tier name plus the tier's `model`, `effort`, `max_turns`, `price_per_mtok` from `factory.yaml`. `ModelSpec.for_role(config, role, replan=False)` builds it through `FactoryConfig.model_for`, so the implementer's re-plan tier comes from `implementer_replan_tier`. The tier name is kept because the `costs` table records it.
2. **`SessionResult` holds plain JSON values** (decision 0023), so it can go into the run state and checkpoints with no custom types. `status`, `cost_method`, and `role` reuse the database enums (`SessionStatus`, `CostMethod`, `Role`), which are `StrEnum`s and dump to their string values. `cost_usd` is a `float` (`>= 0`); `checks` is `dict[str, str]` (the §7.8 `verified.checks` shape); `model` is the model ID the session actually ran on. Unknown fields are rejected.
3. **`structured_output` is validated JSON** (`dict | None`): the runner validates the session's output against `output_schema` and stores `model_dump(mode="json")`. Callers rebuild the model with `schema.model_validate(...)`. A failed session may return `None`.
4. **`agent_notes` is `dict[str, Any]` here.** The Pydantic model for `agentNotes` belongs to the handoff-record schema (E1-S7-T1, `records/schema.py`), which validates it.
5. **The protocol is synchronous**, like the graph nodes (`graph/nodes.py`).
6. **The fake counts attempts itself.** `run_session` has no attempt argument, so `FakeAgentRunner` numbers calls per `(task_id, role)` from 1 and looks up `(task_id, role, attempt)`. A new fake instance starts counting again at 1. Every call is recorded in `runner.calls` (with its attempt), and `unused_scripts()` lists scripts never called.
7. **File edits are a `FakeSession(result, edits)` script.** `edits` maps a path relative to the runner's `workdir` to new text, or `None` to delete. The fake writes them before returning, and `files_changed` becomes the sorted union of the scripted list and the edit paths. Absolute paths, `..`, and symlinks that resolve outside `workdir` are refused before anything is written. The fake does not run the edit guard (`guard_edit.py` is a container hook, E1-S5).
8. **Script mistakes raise, not return.** `ScriptMissingError` (a `ScriptError` and a `LookupError`) for a missing `(task_id, role, attempt)`. `ScriptError` for: structured output that does not match the schema, a `done` session with no output when a schema was asked for, output scripted when no schema was asked for, and edits with no `workdir`. A test that wants an agent's bad output simulates it with a `failed` result instead.
