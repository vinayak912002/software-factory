# 0072 · Parallel stories run last

- Date: 2026-11-17
- Status: Accepted (owner's decision; the task ID and dependencies are Claude's, "flag if wrong")
- Supersedes: decision 0071 item 2 (E3-S7-T1 last in E3)
- Changes: docs/build-plan.md

## Context

Decision 0071 moved parallel story execution to the end of E3. The owner wants it later still: only after the factory has been tested with the real input pack and real model output.

## Decision

1. **Owner:** parallel stories are the last task of the plan, after testing with real input and real LLM output.
2. **New ID:** E3-S7-T1 becomes **E5-S5-T1** (Parallel story execution, formerly E3-S7-T1), in a new story E5-S5 at the end of the plan. Its goal, done-when, and subtasks are unchanged.
3. **Dependencies:** E3-S5-T2, E2-S1-T2 as before, plus E4-S4-T1 (FT-01 on the input pack reaches the go or no-go: the first full real run), E5-S1-T2 (the full fault suite), and E5-S4-T1 (the last task before it).
4. **Until then** the factory builds one story at a time, whatever `limits.stories_in_progress` says (decision 0071 item 3). No fault test (FT-01 to FT-15) and no epic done criterion in the plan needs parallel stories.
5. E3 now has 13 tasks and E5 has 6. The brief's E3 row still lists parallel stories; that line is left as it is and this decision overrides it.
