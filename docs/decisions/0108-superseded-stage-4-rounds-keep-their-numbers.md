# 0108 · A superseded stage-4 writer round keeps its number

- Date: 2026-11-28
- Status: Accepted. The owner approved setting aside run 6's stale rounds this way. Claude chose the details below; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.6, 7.8
- Changes:
  - `agents/test_writer.py` (`SUPERSEDED_DIR`, `superseded_rounds`);
  - `agents/test_reviewer.py` (`run_story_tests` skips those numbers);
  - `tests/unit/test_review_tests_node.py` (+1).

  No change to the pack or the brief.

## Context

The stage-4 walk reuses saved writer rounds by number on a rerun. In FT-01 run `b19a1ff6-…`, decision 0107 changed the routing after the #8 answer. The two empty writer rounds the old path had made (5 and 6) were then reused as the rewrite answering review 5's rejection.

That review had three findings: the mockito mocks in the AC-005, AC-038 and AC-044 tests are unbound temporaries. Those findings never reached a live writer. The #9 answer was used at a stop it was not written for, and the run escalated again as #10 (`e78d0653-…`).

Moving rounds 5–7 aside is not enough on its own. A fresh round 5 would reuse the session name `…/TLDR-6/-/test_writer/5`:
- `save_record` refuses a different record under that name (`RecordConflictError`);
- `record_cost` keeps the existing row and drops the new session's cost.

## Decision

- Writer round files moved into `runs/<run>/tests/<story>/superseded/` are set aside. Each `write-<n>.json` there marks round `n` as taken.
- `run_story_tests` never runs or reuses a taken number. The next fresh round takes the next free one, so the old sessions keep their records and cost rows, and spend stays complete.
- Setting rounds aside is a manual step. It is needed only when the routing changes in the middle of a run (lesson in `CLAUDE.md`). The factory itself never moves files there.

## Run 6

These files were moved into `tests/TLDR-6/superseded/`:
- `write-5..7`, `result-5..7`;
- `answer-3`, the #9 answer ("keep the committed tests unchanged"). It would have contradicted review 5's findings in the fresh writer's bundle. Its escalation row stays resolved.

The #10 answer asks for the three mock bindings and becomes the new `answer-3`.
