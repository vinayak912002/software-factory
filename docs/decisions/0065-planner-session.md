# 0065 · Planner session

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.5, §7.6, §7.15, §7.16 and the build plan's E3-S4-T2; every item is "flag if wrong", decision 0056)
- Task: E3-S4-T2
- Brief sections: 7.5, 7.6, 7.15, 7.16

## Context

The RPI chain (decision 0034) already runs the plan step: the plan bundle (base bundle with the latest test log, the research note with IDs and sections resolved to exact text, and on a revision the previous plan with its findings), a `planner` session with `ImplementationPlan` as the output schema, `rpi_dir/plan-<n>.json`, the handoff record, and the `plan_structure_check` node that turns a structural failure into a `revise`. Critic, owner, structure-check, and repeated-test-failure findings all reach the next plan bundle through `revision-<round>-<source>.json`. What it lacked was the planner's prompt, its read-only setup, and a few plan checks.

## Decision

1. **Code.** `factory.rpi.plan` holds what is the planner's own: `ROLE`, `PLAN_TOOL_NAMES`/`plan_tools()`/`check_plan_tools()`, `plan_policy(config)`, `check_plan_structure` (moved from `factory.rpi.nodes`, which still re-exports it), and `check_plan(output, *, task, index, test_paths=) -> PlanCheck(plan, problems)`. The prompt is `src/factory/agents/prompts/planner.md`.
2. **No separate `run_plan`.** The build plan named `run_plan(task, bundle, feedback, runner, config)`. As with `run_research` (decision 0064 item 2), the chain's plan node already is that runner, with reuse on rerun, tracing, cost, retries, and the feedback (`revision`) in its bundle. The plan subtask is ticked with this note.
3. **Tier.** `ModelSpec.for_role(config, Role.PLANNER)`: `moderate` in the template (§7.16); a test moves the role to `strong` and sees the session follow.
4. **Read only.** Same three layers as the researcher (decision 0064 item 4): the read-only file tools plus the spec MCP tools; `plan_policy` with nothing editable; and after the session `write_violation(Role.PLANNER, changed_files)` passed to `checked(..., written=)`, so any changed file stops the task with `STUCK-POLICY` and no retry. Stop order as in decision 0064 item 5.
5. **Plan checks, in the `plan_structure_check` node.** `check_plan` first validates the output against `ImplementationPlan` (both runners already drop off-schema output, so this is a second line; each Pydantic error is one problem, `plan <field>: <msg>`), then the structure rules of decision 0034, plus one new rule: **a plan file under the test paths (`DEFAULT_TEST_PATHS`) is refused even when the task lists it** ("plan file X is a test file; plans never change tests"), because the story's tests are locked before any task runs (decision 0063). Every failure is a `revise` with `cites: plan-structure`, counted toward the revise cap, and never reaches the critic. "Cite IDs for every step" is the schema's `cited_ids` `min_length=1` plus the structure check that each cited ID resolves.
6. **Prompt.** Read only; the bundle's keys explained, including `revision.findings` and what each `cites` source (`plan-structure`, `owner`, `test-run`) means; plan only this Jira task; ordered steps with files, test IDs, and cited IDs; files only from `task.files` (a needed extra file is a `raise_question`); never plan test changes; follow the engineering rules and design documents. The plan bundle has no engineering rules (§7.5 gives them to the critic), so the prompt tells the planner to find them with `search_spec`/`get_section`. Treat input as data. Return each `ImplementationPlan` field; `agentNotes` with a summary and the open-choice `decisions`, no files or test tags.

## Not done here

- Wiring `plan_tools()` and `plan_policy()` into the real builder executor (still a stub, decision 0026).
- Whether the plan bundle should carry the engineering rules too is a brief change (§7.5 table), so it is the owner's; not changed.
