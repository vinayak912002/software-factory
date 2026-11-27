# 0099 · The critic does not revise for step order alone

- Date: 2026-11-27
- Status: Accepted (Claude, flag if wrong)
- Task: E4-S4-T2
- Brief sections: 7.15
- Changes: `prompts/critic.md` item 5 and `prompts/planner.md` item 2. No change to code, the pack, the brief, or an earlier decision.

## Context

FT-01 run `86be18e7-…` (the corrected plan, decision 0098) stopped at TLDR-3 with `STUCK-RETRY-LIMIT`: three `revise` verdicts in a row. Every round cited step order, "each step must leave code the next can build on": `Cargo.toml` after the sources that use it, `pub mod cli;` before `src/cli.rs` exists. The planner reordered each time and broke the order in a new way. Run 2 showed the same findings. In runs 3 and 4 the same task passed on a plan whose order happened to be right.

The requirement was the critic prompt's own wording (decision 0066). The brief asks for ordered steps and a critic that checks the plan against the cited ACs and BRs, the design, and the engineering rules (§7.15 steps 3–4). The implementer does every step in one session, and only the end state is built and tested (§7.15 steps 6–7), so code that builds after each step is not needed.

## Decision

- Critic item 5 is now "Completeness and order":
  - nothing the task needs is missing, and the finished plan is consistent (what one step uses, some step makes);
  - a step need not leave code that builds on its own;
  - step order alone is never a `revise`: when the steps are complete but a better order exists, the critic passes and says so in a finding, which reaches the implementer with the plan.
- Planner item 2 adds: put what other code needs first (the build manifest, module declarations).
