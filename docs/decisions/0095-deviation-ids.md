# 0095 · Deviation rows are spec IDs

- Date: 2026-11-27
- Status: Accepted (owner's choice)
- Task: E4-S4-T2
- Brief sections: 7.2, 7.15
- Changes: `spec/parser.py` `ID_PREFIXES` gains `D`. No change to the pack or an earlier decision.

## Context

FT-01 run `a86873e0-…` (15 sessions, 15 minutes) stopped at TLDR-4. Its Jira checklist cites deviation D-07 ("accept `--print-completion`, print a not-supported notice, exit 0") from the "Allowed deviations" table in `05-equivalence-criteria.md`. The spec index knew only `BR-` and `AC-` IDs, and §7.15's plan rule requires every step to cite a known spec ID. So the planner raised `STUCK-MISSING-INFO`: a step for that subtask could cite nothing that was true. TLDR-9, 23, 24, and other tasks cite D-01 to D-08 too.

The owner chose to index the deviation rows (over letting plan steps cite a whole rule section).

## Decision

- `ID_PREFIXES = ("BR", "AC", "D")`. A table row `| D-07 | … |` (or a heading or bold definition) in `build-input/` is now a spec entry, like a BR or AC. It is citable in plans, critiques, and code reviews, `get_rule("D-07")` returns its row, `search_spec` finds it, and bundles quote it when it is mentioned.
- Deviations carry no coverage rule. The plan checks and stage 4 select ACs and BRs by prefix, so no D entry needs a test, a tag, or a Jira link. The tldr pack and the smoke pack both check `READY`.

## Consequences

- A pack whose text uses `D-<number>` for something else gets those as spec entries too. If that happens, the prefix list becomes a manifest setting.
