# 0071 · One story end to end before parallel stories

- Date: 2026-11-17
- Status: Accepted (owner's decision; the placement details are Claude's, "flag if wrong")
- Task: plan change after E3-S6-T1
- Changes: docs/build-plan.md (E3-S7 order and dependencies)

## Context

The build plan put E3-S7-T1 (parallel story execution) next, before E3-S7-T3 (builder container sessions) and E3-S7-T2 (PRs, merging, cleanup), and E3-S7-T3 listed it as a dependency.

## Decision

1. **Owner:** build the factory for a single story first. Parallel stories come once one story runs end to end, because adding them is simpler then.
2. **New order:** E3-S7-T3 → E3-S7-T2 → E3-S7-T1. E3-S7-T3 no longer depends on E3-S7-T1; E3-S7-T1 stays in E3 and runs last in it (Claude's placement).
3. **Until E3-S7-T1:** stories run one at a time, whatever `limits.stories_in_progress` says; E3-S7-T2's merge flow handles one story at a time. Neither the config nor the brief changes.
4. E3's done criteria are unchanged: the smoke pack has one story (`SMOKE-2`).
