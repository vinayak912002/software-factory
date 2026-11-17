# 0073 · Builder-container sessions: stdin request, stdout outcome, four mounts

- Date: 2026-11-17
- Status: Accepted. The choices below were made inside the task (decision 0056); **flag any that are wrong**.
- Brief sections: 7.7, 7.13, 7.17, 9
- Task: E3-S7-T3
- Builds on: decisions 0026 (agent loop inside the builder container), 0029 (`/questions` mount), 0031 (builder image), 0032 (guards), 0042 (tool calls), 0052 (this task)

## Confirmed (subtask 1)

| Need | Confirmed | Where |
|---|---|---|
| Input | `docker run -i` "keeps the container's STDIN open, and lets you send input to the container through standard input" | Docker docs, `docker container run` reference; checked on this engine: `echo '{"hello":1}' \| docker run -i ... sh -c cat` printed it back |
| Output | A foreground `docker run` gives the container's stdout and stderr to the CLI as separate streams (`2>/dev/null` kept only stdout) | this engine (Docker 29.6.2) |
| Exit codes | `docker run` exits **125** when Docker itself fails (here: `--network no-such-net`) and otherwise with the container's own code (`exit 3` → 3) | this engine; the docs page does not list the codes |
| `--rm` | removes the container when it exits; it does not stop a running one, so a killed CLI leaves the container running | Docker docs; the timeout test |
| SDK logs | The SDK's console log handler is `Console(stderr=True)` (Rich) or a default `StreamHandler` (stderr) | `openhands/sdk/logger/logger.py` |
| SDK files | `LocalConversation` with no `persistence_dir` keeps its event log in memory and writes nothing to the workspace (log line "falling back to InMemoryFileStore"; the worktree held only the session's own edit) | `conversation/conversation.py`; integration test |
| Finish | With a `response_schema`, the `finish` call's arguments are the SDK's own `message` plus the schema's fields side by side | `tool/tool.py` `_split_response_arguments`, `tool/builtins/finish.py` |

## Decision

1. **Request on stdin, outcome on stdout.** The executor writes one JSON `WireRequest` to the container's stdin: role, task ID, instruction, LLM settings (model, proxy URL, **session key**, effort, usage ID), turn and budget limits, the output schema as `<module>:<qualname>`, and the context fraction. Unknown fields are refused. The container prints one `FACTORY-SESSION-OUTCOME <ExecutionOutcome JSON>` line, or one `FACTORY-SESSION-ERROR {...}` line if it could not run the session. No mounted output folder is added.
2. **The key only on stdin.** `docker run` gets no `-e`, `--env`, or `--env-file`, so the key is in no process environment (the integration test reads `os.environ` in the container: no `sk-` value), not in `/proc/1/environ`, and not in `docker inspect`. This answers decision 0032's open point ("keep the proxy session key out of the terminal's environment"). The entrypoint never puts it into `os.environ`.
3. **The entrypoint is `python -I -m factory.agents.container_executor`** (the image's new `CMD`, which the executor also passes explicitly). It moves fd 1 onto stderr before running, so anything a tool, the SDK, or the MCP launcher prints cannot corrupt the outcome line, and writes the outcome on a private copy of the original stdout. It refuses to start without `/bundle/guard-policy.json`.
4. **The container decides its own hooks, MCP server, and tools.** The wire format has no hook or MCP config: inside, they are always `guard_hook_config()` and `builder_image.spec_server_config()`, so the host cannot make the container run a command of its choosing. Tools come from the role (`ROLE_TOOLS`); a role with no builder session (`retro`, `holdout_test_writer`) is refused. The output schema loads only from `factory.*` modules. `ExecutionRequest.hook_config`/`mcp_config` are therefore ignored by this executor.
5. **Tools for two roles that had none.** The test writer gets the implementer's tools (`terminal`, `file_editor`, `glob`, `grep`, all guarded; its policy makes only the test paths editable). The test reviewer gets the researcher's read-only set. (flag if wrong)
6. **Mounts, exactly four:** the story's worktree at `/workspace` (rw), the pack snapshot at `/pack` (ro), a per-session staging folder at `/bundle` (ro), and the task's `questions_dir(rpi_dir(run, story, task))` at `/questions` (rw, decision 0029). The staging folder is `runs/<run>/sessions/<container>/bundle/` and holds a copy of only this task's bundle plus the session's `guard-policy.json`; so the session cannot see other tasks' bundles, and the policy cannot be changed by the agent. It is kept after the session (no secret in it). The agent sees the bundle at `/bundle/<bundle file name>`.
7. **Hardening flags:** `-i --rm --name factory-session-<12 hex> --read-only`, tmpfs `/tmp` and `/home/builder` (`rw,exec,nosuid`, as decision 0033), `--network builder-net`, `--user 10001:10001`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--workdir /workspace`. No `-p`, no `-v`, no socket. The network is `builder_image.NETWORK` = `builder-net` (not a config key yet).
8. **Timeout and cleanup.** The executor's timeout defaults to `session_key_ttl_minutes × 60`, the runner's own. On timeout the CLI is killed, `docker rm -f <name>` runs (always, in a `finally`, on success and failure too), and the executor raises `SessionTimeoutError`, which the runner now treats like its own timeout (`stopped`, `stop_reason: timeout`, key revoked).
9. **Failures.** Exit 125 with no outcome → `ContainerStartError` (an `InfrastructureUnavailableError`, `STUCK-PERMISSION`): Docker, the image, or the network is missing. Any other exit without an outcome → a `failed` `ExecutionOutcome` with `error_code: ContainerSessionError` and the error line or stderr tail, so the step's normal retry applies.
10. **Log.** The container's stderr is saved to `runs/<run>/logs/sessions/<container>.log`, scrubbed line by line with `Scrubber.from_config(config)` plus the session key (`Scrubber.text` shortens values over its attribute limit, so the log is not scrubbed as one string).
11. **Policy seam.** `ExecutionRequest.bundle_path` (new) carries the host bundle path; `OpenHandsAgentRunner` fills it. The executor gets the session's policy from `policy_for(request)`; `story_policy_for(config, run_id=, story_key=, plan_files=)` wraps `test_lock.story_policy`. For implementer and fix sessions the editable files come, by default, from the session's own bundle (`plan_files_from_bundle`, follow-up below). One executor serves one story (worktree and pack snapshot are constructor arguments), matching the `runner_for(story, worktree)` seam of the stage nodes.
12. **Test seam.** `InProcessExecutor` and `run_conversation` take `llm_factory` (default `build_llm`); the integration test replaces the container command with a `python -I -c` that calls the same `container_executor.main(llm_factory=<TestLLM>)`. Production code has no scripted-LLM switch.

## Limits (known)

- **Linux hosts:** the container writes as uid 10001. Docker Desktop on Windows maps bind-mount writes to the host user; on a Linux host the worktree and questions folder must be writable by uid 10001 (or the uid changed). Not handled here; the factory runs on Windows today.
- An agent runs as the same user as the entrypoint and could, in principle, write its own fake outcome line through `/proc/1/fd`. The outcome's guard blocks and tool calls are then not trustworthy; the worktree diff the orchestrator checks after every session (decisions 0064–0067) remains the backstop, as decision 0032 already accepts for guards.
- The SDK's `read_file`/`list_directory` (the read-only roles' tools) are not in `guard_checks.GUARDED_TOOLS`, so the secrets guard does not check them. The container holds no secret and no `holdout/` (only the four mounts), so they cannot reach one; recorded as an issue for the guard owner.
- LiteLLM tries to fetch its remote price map on start and falls back to its bundled copy (no internet on `builder-net`). Harmless; a log line per session.
- Package registries are still unreachable from `builder-net` (decision 0031); unchanged.
- No production node builds a `BuilderContainerExecutor` yet; E3-S7-T2's real-agent smoke build wires `runner_for` with it and `story_policy_for(config, run_id=, story_key=)`.

## Follow-up: plan files for code sessions (owner's request, 2026-11-17)

13. **The editable files come from the session's bundle.** `bundle_plan_files(role, bundle)` reads `approved_plan.files` for the implementer (what `BundleBuilder.implement` writes) and `editable_files` for fix (what `fixer.fix_bundle` writes); `PLAN_FILES_KEYS` names the two paths. These are the same lists the chain checks after the session (`implement.out_of_plan`, `fixer.outside_files`), so the guard and the after-session check cannot disagree, and no node or the `AgentRunner` interface had to change. The bundle is written by the orchestrator before the session and the host reads it, not the agent. (flag if wrong)
14. **Fail closed.** A code session whose bundle names no files, an empty list, or a non-string entry is refused before any container starts (`ValueError`). After building the policy, `story_policy_for` checks that a code role's `editable` equals the files, with tests locked and test runs blocked, as `implement_policy`/`fix_policy` do. Read-only roles get nothing editable whatever their bundle holds. A caller can still pass its own `plan_files`.
15. **Tests:** the existing implement-chain and fix-round tests now assert `bundle_plan_files` on the real bundles the chain wrote; the image test's fix session takes its editable file from its bundle through `story_policy_for`.

## Verification

- `uv run pytest tests/unit/test_container_executor.py` (fake `docker`): mounts, user, flags, no socket, key only on stdin, outcome parsing, failures, timeout, cleanup, wire format, role tools, policies.
- `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_container_session.py`: one scripted `TestLLM` session in the real image (file edit allowed, edit outside the plan blocked by the guard, terminal call, spec MCP `get_rule`, structured `finish`), key absent from the environment, a hung session removed at its timeout, and `builder-net` reaching `llm-proxy` but not `pypi.org`.
