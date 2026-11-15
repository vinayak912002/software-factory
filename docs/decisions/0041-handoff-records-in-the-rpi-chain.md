# 0041 · Handoff records in the RPI chain: agent notes, verified, and lookup

- Date: 2026-11-15
- Status: Accepted. Item 1 is the owner's (asked this session). Items 2–10 were made inside the task; **flag any that are wrong**.
- Brief sections: 7.1, 7.8
- Task: E1-S7-T3
- Builds on: decisions 0025 (runner interface), 0026 (OpenHands SDK), 0034 (RPI chain), 0036, 0037, 0040 (records)

## Owner's decision

1. **Agents return `agentNotes` through the `finish` tool.** Every session's `finish` tool carries a response schema built by `factory.agents.openhands_runner.finish_schema(role_schema)`: `{output: <role schema>, agentNotes: AgentNotes}`, or `{agentNotes: AgentNotes}` for a role with no output schema (the implementer). The runner splits the response into `SessionResult.structured_output` and `SessionResult.agent_notes`. This covers every role, including later test writers and reviewers, and leaves the RPI schemas unchanged. Rejected: an MCP tool that writes a notes file (notes are silently empty when it is not called), a field in each RPI schema (every later role needs it again), and the RPI side only (real sessions would save empty notes until E2). This extends the task's Files list with `src/factory/agents/openhands_runner.py` and `tests/unit/test_openhands_runner.py`.

## Design (inside the task, flag if wrong)

2. **Finish schema details.** Both top-level fields are required, so a `finish` call without notes goes back to the model as a tool error and does not end the session. Each notes field may be empty. The wrapper class is cached per role schema, so the SDK's per-class schema cache still works. The `agentNotes` description tells the agent to name only files it changed and test tags that ran. `split_finish(raw, schema)` validates the two parts separately: a bad output never discards good notes, and the reverse. A missing role output still makes the session `failed` (decision 0026). Missing notes give `{}`.
3. **`verified` comes from tool output only** (`factory.records.sink.build_record`). `SessionResult.files_changed` and `SessionResult.checks` are the agent's claims and are never used.
   - `filesChanged`: `snapshot_worktree` writes the worktree to a git tree through a temporary index (`GIT_INDEX_FILE`; tracked files and untracked, not-ignored files), before and after the session. `git_changes` lists every path whose content differs between the two trees. The worktree's own index and files are not touched. A file rewritten with the same text is not changed.
   - `commit`: the new `HEAD` when it moved during the session, else `null`. Nothing commits yet (E3-S4-T4).
   - `tests` and `checks`: only an implementation session has them, from the test run that follows it (`tests-attempt-<n>.json`).
   - `costUsd`: `SessionResult.cost_usd`.
4. **When a record is sent.** Research, plan, and critique sessions send their record right after the session, before the question and retry checks. An implementation session sends it from `test_run`, after its tests. When the session is not usable (failed, stopped, or it raised a question), it sends right away with no tests, because no test run follows. Every session, including a failed one, sends exactly one record.
5. **Notes that fail the §7.8 reference check, or do not validate, are dropped.** The record is saved with empty `agentNotes` and status `failed`, and a `record_notes_dropped` event lists the problems. The notes cannot be kept, because a record with them does not validate. The raw notes stay in the session file under `rpi_dir`. Routing does not change: the chain follows the session's own status, not the record's.
6. **Repeat safety.** The git diff is saved in the session file (`rpi_dir/<step>-<n>.json`, key `worktree`) before the node returns, and the record is rebuilt from that file. A rerun of a node therefore sends the same record again, and `save_record` writes nothing new.
7. **Snapshots only with a sink.** `RpiContext.snapshot` (default `snapshot_worktree`) runs only when `RpiContext.on_record` is set. Without a sink, the session file's `worktree` is `null`, and the worktree does not have to be a git repository.
8. **`database_record_sink(session_factory)`** opens one transaction per record: `save_record`, then `trim_story_records` on the record's story (decision 0040 item 4), then commit.
9. **What a bundle carries.** `RpiContext.handoff_lookup(run_id, task)` is called just before each bundle is built, and is not called when a saved session is reused. `database_handoff_lookup(session_factory)` returns, by exact `stories.id` and `tasks.id`, the story-level records of the task's story (test writer, test reviewer), then each blocking task's records in `depends_on` order, each in save order. The task's own earlier records are not included, because their outputs already reach its bundles directly (research note, plan, findings). Without a lookup, the fixed `RpiContext.handoff_records` is used as before. A missing story or blocker row raises `RecordStoreError`.
10. **Session names.** `<run>/<story>/<task>/<role>/<attempt>`, where `<attempt>` is the step's session number `n`, and the role is `STEP_ROLES[step]` (research → researcher, plan → planner, critique → critic, implement → implementer).

## SDK API confirmed (`openhands-sdk` 1.62.0, installed source)

- `Tool(name="FinishTool", params={"response_schema": M})` with `include_default_tools=[]`, used now for every role (`tool/tool.py`, `tool/builtins/finish.py`).
- Reserved top-level response fields are `kind`, `security_risk`, `structured_output`, and `summary` (`_RESERVED_RESPONSE_FIELDS`), and `FinishAction` has `message`. `output` and `agentNotes` do not collide with any of them. `summary` inside `agentNotes` is nested, so it is allowed.
- `_split_response_arguments` keeps the schema's top-level properties, validates them with `M.model_validate`, and stores `model_dump(mode="json")`. The wrapper serializes by alias, so `agentNotes` and `followUps` keep their wire names. `parse_response` validates again with `by_name=True`.
- Probe: the wrapper's tool parameters are `agentNotes`, `message`, `output`, and `summary`. A call with `output` and `agentNotes` splits into the role's output and full notes. A call without `agentNotes` raises `ValidationError`.

## Open

- **Strictness for roles that change nothing.** Under item 5, a planner or critic whose notes name a task file (`src/cache.rs`) or a test tag (`@AC-001`) fails the check, because the session changed no file and ran no test. This is §7.8's rule as written, and the finish description warns the agent. If it drops too many notes from planners and critics, a later task could check those roles against the plan's files and test IDs instead.

## Not done here

- Setting `tasks.commit_sha` and `verified.commit` from a real commit is E3-S4-T4.
- The test writer, test reviewer, code reviewer, and fix sessions save their records in E3-S2 and E3-S5 (decision 0037).
- Rendering records into the story's progress file is E3-S7-T2.
