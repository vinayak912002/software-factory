# 0087 · The verifier image, its guard, and the holdout test writer

- Date: 2026-11-26
- Status: Accepted (the owner chose the two options marked below; Claude chose the details, flag if wrong)
- Task: E4-S2-T1 (verifier container and holdout test writer)
- Brief sections: 7.6, 7.9, 7.13, 9
- Changes: new `factory.yaml` key `verifier.api_contract`; new image `factory-verifier`; new hook `hooks/guard_verifier.py`

## Context

Brief §7.6 gives the holdout test writer "read `holdout/` and the API contract only". The plan mounts the contract at `/api-contract`. Two gaps:

- The pack has no file called the API contract.
- `hidden-scenarios.md` names no AC IDs, but the writer must produce an HS-to-AC map.

The builder guards cannot be reused here either: their secrets guard blocks every read under `holdout/`, which is this session's whole input.

The owner was asked two questions:

- **What goes in `/api-contract`?** The owner chose **a config list plus an AC index**, over the whole build-input snapshot or the AC index alone.
- **What tools and guards does the writer get?** The owner chose **no terminal, plus a path guard**, over giving it a terminal.

## Decision

### The API contract (`verifier.api_contract`)

1. `factory.yaml` gets `verifier.api_contract`, a list of pack files (relative to `build-input/`) or `"<file>#<heading>"` sections. The default is `[]`. The entries are checked like the `bundles` entries.
2. `stage_api_contract` writes the exact text of each entry from the run's pack snapshot to `verifier/<run>/api-contract/<file>`. Sections from the same file go into that file in config order, separated by a blank line. It also writes `acceptance-criteria.json`, every AC's ID and exact text, from the spec index. The folder is rebuilt on every call. *Claude: the AC index always lists every AC, not only the ACs the config names, so the map can name any AC. Flag if wrong.*

### The verifier image (`containers/verifier/Dockerfile`)

3. The image is `FROM factory-builder` (build arg `BUILDER_IMAGE`). That gives "the same base as builder", the same root-owned runtime, and the same hooks, and it lets `docker build -t factory-verifier containers/verifier/` build from a context with no source files. Build the builder image first.
4. The image adds a `verifier` user (uid and gid 10002, apart from `builder` 10001). It creates root-owned mount points `/holdout`, `/api-contract`, and `/verifier`, and a `verifier`-owned `/verifier/tests`. The workdir is `/verifier/tests`. There is no `/workspace`. `CMD` is `python -I -m factory.release.verifier`.

### The session's mounts (`VerifierContainerExecutor`)

5. The executor mounts exactly these four:
   - `holdout/<pack-sha>/` at `/holdout`, read-only;
   - `verifier/<run>/api-contract/` at `/api-contract`, read-only;
   - `verifier/<run>/tests/` at `/verifier/tests`, read-write;
   - the staged bundle and guard policy at `/bundle`, read-only.

   *Claude: only `tests/` of `verifier/<run>/` is mounted, not the whole folder. The writer then cannot reach its own policy, session files, or logs through `/verifier`. Flag if the plan meant the whole folder.*
6. `check_mounts` refuses any source outside `holdout/<pack-sha>/` and `verifier/<run>/` (a worktree, the app clone, the pack snapshot, or `runs/`), and any builder target (`/workspace`, `/pack`, `/questions`). The `docker run` flags are the builder's (`session_docker_args`, now shared): `--read-only`, `--cap-drop ALL`, `no-new-privileges`, no `-e`, and the session key on stdin. The user is `10002:10002` and the network is `builder-net`, which reaches only the LLM proxy. Calling staging is E4-S2-T2's runner, not this session's.
7. Every writer file stays under `verifier/<run>/`, never `runs/<run>/`: the bundles, `session-<n>.json`, the staged `/bundle` folders, `result.json`, and the container log `logs/<container>.log`. Diagnosis sessions read logs under `runs/`, and their records reach builders.

### The guard (`agents/verifier_guard.py`, `hooks/guard_verifier.py`)

8. The tools are `file_editor`, `glob`, and `grep` (owner's choice: no terminal). Every path is therefore in the tool call's input.
9. One `PreToolUse` hook with matcher `*` runs on every tool. It allows `finish`. For the three tools, it allows reads under `/holdout`, `/api-contract`, and `/verifier/tests`, and writes only below `/verifier/tests`. Symlinks are followed (`resolve_path`), glob patterns may not use `..`, and a grep `include` must be a file-name glob. It blocks every other tool, including one it does not know. Any error blocks (exit 2, `|| exit 2`).
10. The policy also allows reading exactly one file: the session's own bundle (`/bundle/<name>`), which the runner's instruction names. `/bundle/guard-policy.json` stays blocked. *Claude: the done-when says "/holdout and /api-contract only"; the bundle holds only IDs and paths. Flag if the bundle should be inlined into the instruction instead.*
11. The builder guards do not run in the verifier, and the spec MCP server is not loaded, so there is no `raise_question`. The prompt asks the writer to record untestable scenarios in `agentNotes.followUps`.
12. A verifier guard block carries `STUCK-SAFETY` (`GUARD_STOP_CODES["verifier"]`), because reaching outside the folders breaks the isolation. *Claude: flag if it should be `STUCK-POLICY`.*

### The writer (`release/verifier.py` `run_holdout_writer(run_id, pack_sha, config, *, runner, ...)`)

13. `snapshot_holdout(pack_path, config)` in `graph/worktree.py` copies `holdout/` to `holdout/<pack-sha>/` read-only. The SHA is the build-input hash, so the folder matches the pack snapshot's name. A different `holdout/` under the same build-input raises `WorkspaceError` instead of reusing stale scenarios. The writer requires both snapshots to exist.
14. The bundle (`writer/bundle-<n>.json`) holds IDs and container paths only:
    - the HS IDs, and each scenario's `name_contains` (`HS-01` → `hs_01`);
    - the contract's files;
    - the tests folder, `framework: pytest`, and `staging_env: STAGING_URL`;
    - from the second try, `revision.problems`.

    *Claude: tests read the staging address from `STAGING_URL`, which E4-S2-T2 sets when it runs them. Flag if the name should come from config.*
15. The output schema is `HoldoutTestReport` `{scenarios: [{hs_id, ac_ids, tests: [{file, name}]}]}`. The orchestrator, not the agent, writes `verifier/<run>/hs_to_ac_map.json` (`factory-hs-ac-map/1`: `{scenarios: {HS: {acs, tests}}}`, IDs only) from the checked report.
16. `check_holdout_tests` checks the report against the files:
    - every HS appears exactly once, and no unknown HS;
    - every AC ID is known;
    - each test is a `test_*.py` file under the tests folder that defines the named function, and the name contains `hs_NN`;
    - **no file under the tests folder repeats `LEAK_WORDS` = 6 words in a row from any scenario's row** (lower-cased letters and digits only).

    Problems name IDs, files, and test names, never scenario text, because they go into the next bundle. *Claude: 6 words; flag if it should be stricter.*
17. A failed check, or a session that is not `done`, is retried in a fresh session with the tests folder emptied, up to `limits.attempts_per_check`. When the tries run out, the result is `failed` with a `STUCK-RETRY-LIMIT` `StopSignal`. A guard block gives `stopped` with the guard's stop. Raising the escalation is the stage-7 node's job (E4-S2-T2 / E4-S3). Events are `holdout_tests_failed` and `holdout_tests_written`, carrying IDs only.
18. Reruns reuse `writer/result.json` with no session. The `session-<n>.json` files saved by an interrupted run count toward the limit.
19. **No handoff record** (decision 0038): the writer has no record sink. The unit test checks that no `session_records` row is written.
20. **Cost.** `CostEntry.story_key` may now be `None`, for a run-level session. `record_cost` writes such a row with `story_id` and `task_id` `NULL`. The column was already nullable, so there is no migration. The session name is `run_session_name(run, role, n)` = `<run-uuid>/-/-/holdout_test_writer/<n>`. The runner's `task_id` is `HOLDOUT`. No `tasks` row matches it, so each session's cap is the smaller of `task_budget_usd` and the run's remaining budget. Retries do not share one task budget; the run budget bounds them all. *Claude: flag if the writer needs its own budget key.*

### Shared container code

21. `container_executor` now exports:
    - `session_docker_args(session, image=, network=, user=, workdir=, command=)` and `ContainerUser`/`BUILDER_USER`;
    - `run_container_session(docker, session, args, request, timeout_seconds=, config=)`;
    - `main(llm_factory=, serve_with=)`.

    `BuilderContainerExecutor` uses them with no change in behaviour (its 39 unit tests and 14 image tests pass).

## Not done here

- Running the holdout tests against staging, and reopening stories from failed scenarios: E4-S2-T2.
- On Windows, the host's `holdout/` folder is not limited to a `verifier` OS user (§7.13 "readable only by the verifier user"). Inside the container only the verifier image mounts it.
