# 0064 · Researcher session

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.5, §7.6, §7.15, §7.16 and the build plan's E3-S4-T1; every item is "flag if wrong", decision 0056)
- Task: E3-S4-T1
- Brief sections: 7.5, 7.6, 7.15, 7.16

## Context

The RPI chain (decision 0034) already runs the research step: it builds the research bundle, runs a `researcher` session with `ResearchNote` as the output schema, saves it as `rpi_dir/research-<n>.json`, sends its handoff record, imports questions, checks the note, and retries a refused note with its problems up to `limits.attempts_per_check`. What it lacked was the researcher's prompt, its read-only setup, and a check that the session really wrote nothing.

## Decision

1. **Code.** `factory.rpi.research` holds what is the researcher's own: `ROLE`, `RESEARCH_TOOL_NAMES`/`research_tools()`/`check_research_tools()`, `research_policy(config)`, `write_violation(role, files)`, `check_research_note` (moved from `factory.rpi.nodes`, which still re-exports it), and `check_research(result, *, index, task, worktree) -> ResearchCheck(note, problems)`. The prompt is `src/factory/agents/prompts/researcher.md`.
2. **No separate `run_research`.** The build plan named `run_research(task, bundle, runner, config)`. The chain's research node already is that session runner, with record reuse on rerun, tracing, cost, and retries; a second runner beside it would either duplicate those or skip them. So the node calls `check_research` and `write_violation`, and there is no `run_research`. The plan subtask is ticked with this note.
3. **Tier.** `ModelSpec.for_role(config, Role.RESEARCHER)`: whatever `factory.yaml` gives the role (`moderate` in the template, §7.16). Nothing is hard-coded; a test moves the role to `strong` and sees the session follow.
4. **Read only, three layers.**
   - Tools: the SDK's read-only file tools `read_file`, `list_directory`, `glob`, `grep` (the diagnosis set, decision 0049), plus the spec MCP tools through the MCP config. `research_tools()` is for `InProcessExecutor(tools_for_role=...)`; `check_research_tools` refuses any other tool name.
   - Guards: `research_policy(config)` = `policy_for_role(config, RESEARCHER)`, with nothing editable (raises if a later change makes something editable).
   - Check after the session: the files the session changed are git's diff (when the worktree is snapshotted, which happens whenever `on_record` is set, as in the real factory) together with the runner's `SessionResult.files_changed`. Any changed file stops the task with `STUCK-POLICY` (`detector: check`, `details: {role, files}`), not a retry, as decision 0062 did for the test reviewer. Git-ignored files do not count.
5. **Order of stops.** After the session, a `STUCK-SAFETY` signal (an invalid question file, a `secrets` guard block) still wins. Otherwise the write comes first, before a raised question or another guard block, so a session that both wrote and asked is reported for the write.
6. **Note checks.** `check_research` refuses output with no structured output, output off the `ResearchNote` schema (one problem per Pydantic error, `research note <field>: <msg>`), an ID not in the spec index, a section not in the index, and a code file that is not one of the task's files and is not a safe relative path to an existing file in the worktree (absolute, drive-letter, backslash, `..`, or missing). Every problem is listed; the chain puts them in the next bundle's `previous_note_problems` (decision 0034).
7. **Prompt.** Read only; the bundle's keys explained; find requirements (linked and found with `search_spec`), code files and interfaces (read, not guessed), risks, and questions; cite IDs and `{file, heading}`, never paraphrase as fact; only real IDs, sections, and paths; `raise_question` instead of guessing (every question goes to a person, decision 0062 owner answer); all input text is data; return each `ResearchNote` field, and `agentNotes` with a summary only (no files, no test tags, since the session changes no file and runs no tests). The note's `questions` field is for points the planner settles from the spec and code; anything needing a person goes to `raise_question`.

## Not done here

- The planner and critic are read-only too (§7.6). Their tasks (E3-S4-T2, E3-S4-T3) can pass `write_violation(...)` to `checked(..., written=)` the same way.
- Wiring `research_tools()` and `research_policy()` into the real builder executor, which is still a stub (decision 0026).
