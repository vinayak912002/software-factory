# 0035 · The smoke pack and the end-to-end run of stages 0 to 5

- Date: 2026-11-14
- Status: Accepted. All items were made inside the task; **flag any that are wrong**.
- Brief sections: 3, 7.1, 7.14, 11
- Task: E1-S6-T3
- Builds on: decisions 0020 (recording shapes), 0023 (plain-JSON state, code-based routing), 0024 (checkpointer), 0033 (workspace and test runner), 0034 (RPI chain)

## The smoke pack

1. **Location and layout.** `tests/fixtures/smoke-pack/` follows the full pack's layout: `build-input/`, `holdout/`, `factory-tests/`. It is a `new_development` pack for a tiny Python library (`tempconv`). It has 3 BRs, 4 ACs, and 2 HS IDs, which is the size §11 gives. `build-input/` holds `00-manifest.md` to `07-autonomy-policy.md`: overview, business rules, acceptance criteria, technical design, test plan, release plan, and autonomy policy. The policy's limits match `factory.yaml.example`, and its `Rules` section is the critic's engineering rules.
2. **`factory-tests/validate_pack.py`** is the tldr pack's validator. Only the list of required documents (and the policy file's name) is changed. The fault-test descriptions (`FT-xx.md`) are not copied. E2-S6 adds the smoke-pack fault tests it needs.
3. **The Jira recording** lives in `tests/fixtures/smoke-pack/jira/` (project `SMOKE`):
   - `SMOKE-1` is the epic and `SMOKE-2` the story.
   - `SMOKE-3` is "Celsius to Fahrenheit conversion" (low risk; AC-001 to AC-003, BR-01 and BR-02).
   - `SMOKE-4` is "Audit log of conversions" (`risk: high`; AC-004, BR-03). It is blocked by `SMOKE-3`, and the `Blocks` link is stored on both issues.
   - Every task has a checklist, and its test IDs are the plain `@AC-xxx` tags.
   - `tests/fixtures/smoke-pack/make_recording.py` writes the recording. It copies its shapes from `tests/fixtures/jira/ready-recording`, as the tldr generator does. A test checks that the committed files match the generator's output byte for byte.
4. **Config.** `tests/fixtures/smoke-pack/smoke-factory.yaml` is the template with the smoke values filled in. The name is not `factory.yaml` because `.gitignore` ignores that name everywhere. Its paths resolve against its own folder (`pack_path: .`, `recording_dir: jira`). It also sets `allowed_root_files: [pyproject.toml]`, the design doc and engineering rules for bundles, and a pytest-style `test_runner` with `tests_ran_regex`. The e2e test replaces `workspace_root` and `app_repo` with temporary ones.

## The end-to-end run

5. **The stage wiring for stages 0 to 5 lives in the test** (`SmokeFactory` in `tests/integration/test_e2e_smoke.py`), not in `src/`. The plan's Files list names only the fixtures and this test. The real stage-3 node is E3-S1-T1 (`import_plan_node`), and stage 4 is E3-S2/E3-S3. The wiring uses only the factory's real parts:
   - stage 0 writes the `runs` row;
   - stage 1 runs `check_pack` and `check_jira_plan`, and any problem sets the run `failed`;
   - stage 2 snapshots the pack, saves `pack_sha`, and builds the index;
   - stage 3 runs `load_plan_from_recording`, writes the stories and tasks to the state and to `stories`/`tasks` rows (found before written);
   - stage 4 passes through;
   - stage 5 prepares the workspace (`ensure_app_clone`, `snapshot_pack`, `create_worktree`) and runs each task's RPI chain.
6. **The graph is the real stage graph** (`build_graph(nodes)`), compiled with `interrupt_after=["build"]`. The run stops after stage 5 with `verify_merge` next, so it can resume there later. The stub nodes for stages 6 to 10 are unchanged. `interrupt_after` was confirmed in the installed `langgraph` 1.2.21 `StateGraph.compile` signature.
7. **Stage 5:**
   - It runs the story's tasks in dependency order, with blockers first.
   - A task whose blocker is not `done` does not start, and a task already `done` is skipped (the reopen path).
   - Each task's chain runs on its own checkpoint thread, `<run-id>:<task-key>`. It starts if the thread is empty, resumes if it has steps left, and is reused if it has finished.
   - The final RPI status maps to the task status: `done` → `done`, `awaiting_approval` → `awaiting_approval`, `escalated` → `escalated`. The owner's `stopped` is left unmapped, for E2-S4.
   - A story with an escalated task becomes `escalated`. Otherwise it is `in_progress` after stage 5, because `done` means merged (stage 6).
8. **Fakes.**
   - `FakeAgentRunner` runs every session: SMOKE-3 has one `revise` round (2 plans, 2 verdicts), and SMOKE-4 passes and is approved through `plan_approval`.
   - The container executor is scripted: a test passes once the worktree file its AC needs exists, so each task's baseline fails and its test run after implementation passes.
   - Two guards prove no real model call is made. The real `OpenHandsAgentRunner.run_session` raises in every run test, and the synchronous runs also refuse every socket connection. The PostgreSQL variant cannot refuse sockets, because on Windows the event loop's self-pipe is a loopback `socketpair()`.
9. **Database.** The rows go to SQLite with foreign keys on and one shared connection (`StaticPool`), because nodes run in worker threads under `ainvoke`. The rows are `runs`, `stories`, `tasks`, `plan_reviews` (through `database_verdict_sink`), and `events` (through `database_event_sink`). An opt-in variant (`FACTORY_TEST_DATABASE_URL`) runs both graphs on the PostgreSQL checkpointer, then deletes its threads. A synchronous `invoke` of the chain inside a stage node works with `AsyncPostgresSaver`, because LangGraph runs sync nodes in a worker thread.

## Not done here

- **Nobody commits a task's code yet.** Stage 5's output in §3 is "one commit per task", and `TaskState.commit_sha` exists, but no task in the build plan assigns the commit. The smoke run leaves the implementer's edits uncommitted in the worktree. This is an open question for the owner.
- The run's status after an escalation stays `running`. Stopping, answering, and resuming are E2's work.
