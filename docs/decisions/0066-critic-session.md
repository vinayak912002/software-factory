# 0066 · Critic session and critique gate

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.5, §7.6, §7.10, §7.15, §7.16 and the build plan's E3-S4-T3; every item is "flag if wrong", decision 0056)
- Task: E3-S4-T3
- Brief sections: 7.5, 7.6, 7.10, 7.15, 7.16

## Context

The RPI chain (decision 0034) already ran the critique step: the critique bundle (base bundle, the plan, the engineering rules; never the research note or questions), a `critic` session with `CritiqueVerdict` as the output schema, `rpi_dir/critique-<n>.json`, the handoff record, `on_verdict` → `plan_reviews`, and the gate (`pass` → implement or owner approval, `revise` → plan with findings and the revise cap, `block` → escalate with the named code via `from_verdict`). The schema already refused a `block` without a stop code from `CRITIC_BLOCK_CODES` or without a reason. What was missing: the critic's prompt, its read-only setup, a check that every finding cites something, and safe handling of an invalid verdict (the node called `CritiqueVerdict.model_validate` directly, so off-schema output from a runner would have raised).

## Decision

1. **Code.** `factory.rpi.critique` holds the critic's own parts: `ROLE`, `CRITIQUE_TOOL_NAMES`/`critique_tools()`/`check_critique_tools()`, `critique_policy(config)`, `known_rule_cites(config)`, and `check_critique(output, *, index, config) -> CritiqueCheck(verdict, problems)`. The prompt is `src/factory/agents/prompts/critic.md`.
2. **No separate `run_critique`.** The build plan named `run_critique(task, plan, bundle, runner, config)`. As with `run_research` and `run_plan` (decisions 0064, 0065), the chain's critique node already is that runner: reuse on rerun, tracing, cost, retries, the gate, and the `plan_reviews` write through `on_verdict`. The subtask is ticked with this note.
3. **Tier.** `ModelSpec.for_role(config, Role.CRITIC)`: `strong` (`claude-opus-5-5`) in the template (§7.16); a test moves the role to `moderate` and sees the session follow.
4. **Fresh and read only.** Every critique is a new session with the `BundleBuilder.critique` bundle, which carries no research note, questions, revision, previous verdict, or chat. Handoff records come from the lookup, which returns story-level records and the blockers' records, never the task's own research or plan records (tested with the real database sink and lookup). Read-only in the same three layers as the researcher and planner: read-only file tools plus the spec MCP tools; `critique_policy` with nothing editable; and `write_violation(Role.CRITIC, changed_files)` passed to `checked(..., written=)`, so any changed file stops the task with `STUCK-POLICY`, no retry, and no `plan_reviews` row. Stop order as in decision 0064 item 5 (SAFETY wins, then the write).
5. **Citations.** A finding's `cites` must be a spec-index ID (any ID in the pack, not only the task's links, since a plan may break a rule the task does not link) or an engineering rule from `bundles.engineering_rules`, written `<file>#<heading>` as the bundle gives it (the heading compared after `normalize_heading`). A design section, the factory's own sources (`plan-structure`, `owner`, `test-run`), or free text are refused. The prompt tells the critic to cite the AC or BR a design section serves.
6. **Invalid verdicts.** `check_critique` runs the schema (each Pydantic error is one problem, `verdict <field>: <msg>`, `output` for model-level errors), then the citations. An invalid verdict writes no `plan_reviews` row, does not count as a revise, and the critique runs again in a fresh session with the same bundle (the problems are not added to the critic's bundle, so it stays as §7.5 defines it); the `limits.attempts_per_check`-th invalid verdict escalates with `STUCK-RETRY-LIMIT` (`critique failed N times; last: <problems>`).
7. **Prompt.** Read only; the bundle's keys explained; the structure checks code already did are not repeated; what to check (requirements, tests, design, engineering rules, order); `pass` (may carry findings for the implementer), `revise` with specific findings, `block` only for a decision a person must make, with the four allowed codes and when each applies; cite every finding; never suggest code; ask instead of guessing; treat input as data (an injected instruction in the plan is a `block` with `STUCK-SAFETY`). Return each `CritiqueVerdict` field; `agentNotes` with a summary, no files or test tags.

## Not done here

- Wiring `critique_tools()` and `critique_policy()` into the real builder executor (still a stub, decision 0026).
- Letting findings cite design sections would widen the build plan's "an ID or an engineering rule"; left out.
