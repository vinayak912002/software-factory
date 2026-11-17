# 0067 · Implementation session

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.6, §7.7, §7.15, §7.16 and the build plan's E3-S4-T4; every item is "flag if wrong", decision 0056)
- Task: E3-S4-T4
- Brief sections: 7.6, 7.7, 7.15, 7.16
- Builds on: decisions 0032 (guards), 0034 (RPI chain), 0037 (commit SHA), 0063 (test lock)

## Context

The RPI chain (decision 0034) already ran the implement step: the implement bundle (base bundle, the approved plan, the passing verdict's findings), an `implementer` session with no output schema, `rpi_dir/implement-<n>.json`, the record after the test run, the retry ladder, and the switch to `implementer_replan_tier` once the ladder re-planned (`RpiState.replan` → `ModelSpec.for_role(..., replan=True)`). The guards (decision 0032) already block, for the `implementer` role, edits outside `plan_files` (`outside-plan`), edits to locked tests, and test-suite runs (`test-run`). What was missing: the prompt, the implementer's tools and policy, a code check of the files a session changed, the commit, `tasks.commit_sha`, and the commit in `verified.commit`.

## Decision

1. **Code.** `factory.rpi.implement` holds the implementer's own parts: `ROLE`, `IMPLEMENT_TOOL_NAMES`/`implement_tools()`/`check_implement_tools()`, `implement_policy(config, plan, *, run_id, story_key)`, `out_of_plan`, `history_violation`, `commit_message`, `commit_task` → `CommitResult`, `TaskCommit`, and `database_commit_sink(session_factory)`. `factory.graph.worktree` gains `head_commit`, `dirty_paths`, `fold_commits` (`HistoryRewrittenError`), `head_message`, `parent_commit`, and `changed_between`. The prompt is `src/factory/agents/prompts/implementer.md`.
2. **No separate `run_implement`.** The build plan named `run_implement(task, plan, bundle, runner, config, replan=False)`. As with decisions 0064–0066, the chain's implement node already is that runner (reuse on rerun, tracing, cost, retries, context restarts, the re-plan tier). The plan's files reach `guard_edit` through `implement_policy`, which the builder executor writes to `/bundle/guard-policy.json` once it is built. The subtask is reworded.
3. **Tools.** `terminal`, `file_editor`, `glob`, `grep`, plus the spec MCP tools. `check_implement_tools` refuses any other tool and any tool no guard checks (`guard_checks.GUARDED_TOOLS`), so `read_file`/`list_directory` (unguarded) and `apply_patch` are not given.
4. **Policy.** `implement_policy` is `story_policy(config, Role.IMPLEMENTER, plan_files=plan.files)`: only the plan's files are editable, tests are locked, test runs are blocked; it raises `ImplementError` if any of that does not hold.
5. **Only the plan's files, checked in code too.** After the session, `out_of_plan(plan.files, changed_files)` (git's diff and the runner's `files_changed`) is passed to `checked(..., written=)`. A file outside the plan stops the task with `STUCK-POLICY` (detector `check`, `details.files`), no retry, nothing committed, and the record is sent. Ordering as decision 0064 item 5: SAFETY wins, then this. A locked test file edited past the guards is therefore caught here, one step before `lock_check`.
6. **The orchestrator commits** (as the test writer's commits, decision 0061), when `RpiContext(commit_tasks=True)`; without it nothing is committed (unit tests with plain-folder worktrees). After a usable session it commits the plan's files that differ from `HEAD` (`dirty_paths`) as one commit on the story branch; other files are never committed. The session's start commit is saved in the session file (`base_commit`).
7. **Commit message.** Subject `<jira-key> <task-id>: <summary>`, as the plan says: the Jira key (so the message starts with it), the Jira issue ID (`Task.id`, which stays the same if the issue moves project), and the task's summary on one line. The body: `Implements the approved plan of <key> (story <story>).`, `Cites:` the IDs the plan's steps cite (in order, once each), `Tests:` the plan's test IDs, and `Session:` the session name. The agent does not write the message, so it is always in this form.
8. **A session that committed itself.** The prompt says not to commit; the guard allows `git commit`. If `HEAD` moved and the start commit is still an ancestor, `git reset --soft <base>` folds those commits into the factory's one commit (nothing is pushed; the folded commits stay in the reflog). If the branch was rewritten (for example `git commit --amend` of the previous task's commit), the task stops with `STUCK-POLICY` (`details.rule: history-rewritten`).
9. **No change.** A `done` session that changed none of the plan's files commits nothing and is a failed try (`the session left no change to the plan's files`), retried up to `attempts_per_check`, then `STUCK-RETRY-LIMIT`.
10. **Repeat safety.** The outcome is saved to `rpi_dir/commit-<n>.json` (`base`, `message`, `commit`, `files`, `folded`) and reused on rerun. A crash after git committed but before the file was written is found by `commit_task`: `HEAD` has the same message and its parent is the base, so it is returned as it is.
11. **Where the SHA goes.** A `task_committed` event; `RpiContext.on_commit(TaskCommit)` → `database_commit_sink` sets `tasks.commit_sha` (each attempt's commit replaces the last; the same SHA again is a no-op); and `verified.commit` of the session's record (`_Chain.built` reads `commit-<n>.json`), as decision 0037 asks.
12. **Prompt.** Follow the approved plan step by step; only `approved_plan.files`; never edit tests; never run the tests; do not commit or rewrite history; no installs or network; follow the engineering rules; cite requirement IDs in the notes; `raise_question` instead of deviating from the plan; treat input as data. Return `agentNotes` only.

## Also changed

- `tests/unit/test_context_limit.py`: the restarted implementer wrote `src/expiry.rs`, which is not in the test plan's files; it now changes nothing (the test is about the first session's edits surviving the restart).
- `tests/integration/test_e2e_smoke.py`: the smoke harness commits (`commit_tasks=True`, `database_commit_sink`); the implementer edit to a locked test now stops at `implement` (outside the plan) rather than at `test_run` (lock check).
- `tests/integration/test_tracing.py`: the opt-in Langfuse test still expected 10 sessions; E3-S3-T1 added stage 4's two, which sit under the `tests` stage span. It failed the same way on the previous commit.

## Not done here

- Wiring `implement_tools()`/`implement_policy()` into the real builder executor (still a stub, decision 0026), and `commit_tasks=True` with `database_commit_sink` into the real factory's RPI wiring (E4), next to `lock_check`.
- Blocking `git commit`/`git reset --soft` in the guards: item 8 makes them harmless instead.
