# 0125 · A started story that is escalated keeps its place; answered plan approvals resume in-process

- Date: 2026-11-29
- Status: Accepted. Claude's fix for two routing bugs (flag if wrong). The owner OK'd the fix, the #33 answer, and the run 8 repair.
- Task: E4-S4-T2
- Brief sections: 7.1, 7.15
- Changes:
  - `graph/story_order.py` (`active_story`: a started story that is not `done` stays active, `escalated` included);
  - `tests/integration/test_e2e_smoke.py` (`SmokeFactory.run_task`: a chain that ended `awaiting_approval` is invoked again at `await_plan_approval`);
  - tests: `test_graph_state.py` (2 changed, +2), `test_e2e_smoke.py` (+1).

## Context

In FT-01 run 8 (`698bb84e-…`):
- **The overtake.** At 10:25, TLDR-9 escalated in stage 4 (#32).
  - `active_story` counted an escalated story as finished (decision 0093), so the build stage took the first other ready story, TLDR-18. TLDR-18 had become ready when TLDR-6 merged.
  - TLDR-18's task TLDR-19 started stage 5 with no tests written. The test-lock check stopped it (`STUCK-POLICY`, #33).
  - The docstring already said a story waiting for the owner is never overtaken, but `escalated` was the one case it missed.
- **The plan approval.** At 11:02, the owner passed TLDR-10's plan (#36), but no session ran.
  - In the FT-01 and smoke harness, `run_task` resumed a task's chain only when it had a next step.
  - A chain that waits for a plan approval ends (`awaiting_approval`, `next_step: end`), so stage 5 in the same process left it waiting. Only a process restart, which replays the chain, ever read the answer.
  - The run then waited on #33.

## Decision

- **A started story keeps its place.** `active_story` returns the first started story (stage 4 ran) that is not `done`, whether it is `in_progress`, `escalated`, `needs_rebuild`, or another status. Later stories wait until it is done.
  - A story escalated before stage 4 (a drifted plan, decision 0060) never started, so it does not hold the place.
  - A run whose active story is escalated pauses after `verify_merge`, as before.
- **An answered plan approval resumes in the same process.** `SmokeFactory.run_task` invokes a chain that ended `awaiting_approval` again with `Command(goto="await_plan_approval")`. With no answer, it ends the same way.
- **Run 8 repair (owner OK'd):**
  - #33 was answered on GitHub: "factory bug (decision 0125): TLDR-18 started before its tests were written; nothing to fix; it starts again after its stage 4". Its row was resolved with that answer, and TLDR-19 was set back to `pending`.
    - No decision record was written: the answer is about the factory, not the app, and TLDR-18's worktree is removed.
  - TLDR-18's worktree and its branch `story/TLDR-18-render-pages` were removed. Both were at `main`'s tip with no commits of their own. Stage 4 makes them again from a `main` that will hold TLDR-9.
  - TLDR-19's `diagnosis-c54a49d0-….json` and `questions/` were moved to `rpi/TLDR-18/TLDR-19/superseded/`.

## Addendum: stage 5 waits for the active story's tests

- **The side effect.** On the next restart, TLDR-9 merged and TLDR-18 became active. Its stage 4 escalated (#38, a real design question). Because the escalated story now stayed active, the harness's build stage ran TLDR-18's tasks anyway:
  - TLDR-19 hit the test-lock check again and replayed #33's answer. `resume_task` committed it as a decision record on TLDR-18's branch (`db2aa84`; its subject starts with TLDR-19's key, so it is traceable and was kept);
  - TLDR-19 then stopped again (`d427f319`, #39).
- **Fix.** `SmokeFactory.build` skips the active story while its stage-4 outcome (`tests_status`) is not `approved` or `locked` (`_BUILDABLE_TESTS`). Its tasks wait for the answer. A story with no `tests_status` (a state built by hand) is still built. Test: `test_stage_5_waits_while_the_active_storys_tests_are_escalated`, which fails without the fix.
- **Repair (owner OK'd):**
  - #39 was answered on GitHub as a factory bug, its row resolved, and TLDR-19 set to `pending`;
  - TLDR-19's two diagnosis files and `questions/` were moved to `rpi/TLDR-18/TLDR-19/superseded/2/`.
- **#38 (owner's answer, posted):** `render_page` takes `out: &mut impl std::io::Write` first, so the `:unit` tests capture its bytes in a `Vec<u8>`. This deviates from `06-technical-design.md`'s signature, which is a pack observation for the owner.
