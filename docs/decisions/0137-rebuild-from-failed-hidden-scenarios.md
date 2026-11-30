# 0137 · A failed hidden scenario rebuilds its story: tests first, then a fix, once

- Date: 2026-11-30
- Status: Accepted (design). The owner chose the four points below on 2026-11-30, each Claude's recommendation. Claude chose the mechanics (flag if wrong). Built: E4-S2-T4 and E4-S2-T5 (addenda below).
- Task: plan change (follow-up to decision 0132)
- Brief sections: 7.6, 7.9, 7.10, 7.14

## Context

Decision 0132 sent failed hidden scenarios to the go or no-go gate, because the factory had no way to turn a failure into build work. A no-go that names stories reopens them as `needs_rebuild`. Then nothing builds them:
- stage 5 skips done tasks;
- staging and the saved scenario report are reused;
- the run looped 19 times in run 8.

There is one hard fact behind any fix. The story's locked tests passed while the scenario failed. So a fix task that only reruns those tests passes with no change (decision 0115's "already satisfied").

## The owner's choices

1. **What builders may know:** only the failed AC IDs and a fixed category the factory derives. They never see the scenario text, its HS ID, or expected and actual values.
2. **Shape:** tests first. The story's locked tests are reopened (decision 0105's path) so the test writer adds a test per failed AC that the current code fails. A fresh reviewer approves it, and it is locked again. Then one fix task per story runs the normal RPI chain until those tests pass.
3. **Loop guard:** one automatic rebuild round per story. If an AC of that story still fails a scenario after the round, the story escalates `STUCK-RETRY-LIMIT` (`limit: rebuild_rounds`).
4. **Trigger:** automatic. Stage 7 starts the rebuild itself, within the guard. The owner sees the final result, remaining failures included, at the go or no-go gate.

## Mechanics (Claude, flag if wrong)

### Stage 7: from a report to a rebuild round (E4-S2-T4)

- **The category.** `failure_category(expected, actual)` gives one of four values:
  - `not run`: `actual` is `not run`;
  - `crashed`: `actual` is `<outcome>: <ExceptionClass>` and the class is not `AssertionError`;
  - `wrong exit status`: both values are whole numbers;
  - `wrong output`: anything else, including `WITHHELD`.
- **The round file.** `plan_rebuild(report, hs_map, plan, config, run_id)` groups the failed scenarios by story (HS → ACs → stories, as `reopen_stories` does). Each story's round is written to `runs/<run>/rebuild/<story>/round-<n>.json` (`factory-rebuild/1`). It holds the story, the round, `acs: [{id, category}]`, the report it came from, and `scenarios`. The `scenarios` list holds HS IDs, for the owner only: nothing passes it to a bundle. The file is repeat-safe: the same report gives the same round.
- **The guard.**
  - A story with no round gets round 1: it goes to `needs_rebuild`, and the run goes back through stage 4.
  - A story with `REBUILD_ROUNDS` = 1 round already, whose ACs fail again, gets no new round. It gets one story-level escalation, `STUCK-RETRY-LIMIT` with `limit: rebuild_rounds`, ID `rebuild_escalation_id(run, story)`. The issue lists the rounds and categories, never scenario text.
  - Once the owner answers, the run goes on to the gate. The owner can still say no-go there.
- **Scope of a round.** A round covers only the ACs that failed, and it never reopens an `escalated` story. `verify_hidden_scenarios(reopen=)` keeps its meaning: `reopen=True` now means "plan rebuild rounds", and the FT-01 harness stops passing `reopen=False`.

### Stage 4: tests first (E4-S2-T4)

- **The reopen.** A round writes `tests/<story>/reopen-<n>.json` the way `reopen_story_tests` does, with these values:
  - `escalation_id: null`, `author: factory`, `task_key` = the fix task's key, `rebuild_round` = n;
  - one finding per failed AC: `{cites: "AC-xxx", text: "An independent check of AC-xxx failed (<category>). Add or change a test for AC-xxx that the current code fails, from the AC's text and its BRs."}`.
- **The lock.** `lock.json` is moved to `lock-<n>.superseded.json`.
- **The tests stage.** It picks up a `needs_rebuild` story as the active story. `run_story_tests` consumes the reopen as it does now: a writer round with those findings, then a fresh review, then a new lock.
- **No proof yet.** Stage 4 runs no tests (the compile check was dropped by the owner). The proof that the new test fails comes in stage 5.

### Stages 5 to 7: the fix and the second merge (E4-S2-T5)

- **The fix task.** `<story>-R<n>` (for example `TLDR-25-R1`) is added to the run's `plan/plan.json` under a separate `rebuild` list. The Jira recording, its hash, and the Jira tracker are untouched: the task has no Jira issue, and the tracker skips its key.
  - `ac_ids`: the round's ACs; `br_ids`: their BRs.
  - `files`: the union of the story's task files; `tests`: those ACs' plain tags and unit slices.
  - `risk`: the highest risk among the story's tasks that carry those ACs. So a high-risk fix still gets the owner's plan approval.
  - Summary: `Fix after an independent check: AC-xxx, …`.
- **The bundle.** The research note's bundle gets `rebuild: {round, acs: [{id, category}]}`. It holds no HS IDs and no scenario words.
- **No "already satisfied".** For a rebuild task, an implement session that changes nothing does not end the task. It counts as a failed try (`implement_no_change`), so that path ends in `STUCK-RETRY-LIMIT`. The reopened tests must also fail on the base commit: the first test run of the task, before the implement commit, is recorded. If it passes, the task escalates `STUCK-POLICY` (`limit: rebuild_test_passes`), because the new test does not show the failure.
- **Branch and worktree.** The story gets a new branch, `story/<id>-<slug>-r<n>`, from the current `app_default_branch`. The old one is merged and behind `main`. Its worktree is `worktrees/<run>/<story>` again, since the old one was cleaned up after the merge.
- **The PR.** It is `github/prs/<story>-r<n>.json`, and live mode's reuse matches its own branch. The usual stage-6 review, fix rounds, merge gate, and traceability apply. Traceability accepts the `<story>-R<n>` key for this story.
- **Re-verifying.**
  - Staging deploys the new `main` (new digest).
  - The hidden scenarios run again under a new label.
  - Stage 7 applies the guard to the new report.
  - Evidence (stage 8) uses each story's newest PR, and lists the rebuild rounds and their categories.

## Not in scope

- The holdout test writer is not rerun; the same holdout tests check the rebuilt code.
- A no-go at the gate that names stories still reopens them (decision 0091). That is not a scenario rebuild: no new round is planned for those stories.

## Tests to add

- Unit tests for `failure_category`, the round files, and the guard (`test_rebuild.py`).
- Stage-4 consumption of a factory reopen.
- The rebuild task's plan entry, its bundle (no HS ID, no scenario words), the no-change rule, and the must-fail-first rule.
- A smoke-pack fault test: `test_hidden_scenarios.py` with BR-02's check removed goes through one rebuild, which restores the check. Its scenario then passes at the gate. A second variant, whose rebuild leaves the check out, escalates `rebuild_rounds`.

## Addendum, 2026-11-30: E4-S2-T4 built (Claude, flag if wrong)

- **Code:** `factory.release.rebuild` (`failure_category`, `plan_rebuild`, `rebuild_update`, `answer_rebuild_escalation`, `REBUILD_ROUNDS` = 1, `rebuild_escalation_id`, `round-<n>.json`); `factory.escalation.reopen.factory_reopen`; `verify_hidden_scenarios(reopen=True)` now plans rounds, and `ScenarioReport.rebuild` holds the plan (recomputed, repeat-safe, when a saved report is returned; not saved in the report).
- **The `-r<n>` branch is made now, not in E4-S2-T5.** Stage 4 commits the rewritten tests, so they must land on the new branch from `main`. `create_worktree(..., rebuild_round=n)`; stage 4 passes it while the story is `needs_rebuild` and has a round.
- **Router:** after `staging`, `reopened` goes to `tests` (it went to `build`). After `evidence_gate` it still goes to `build` (a no-go reopen).
- **A waiting rebuild escalation stops the run at staging** (`status: stopped`), even when other stories got rounds from the same report. On resume (`Command(goto="staging")`) the same report gives the same rounds, and they go on.
- **The answer** is recorded with `record_answer`, its decision file committed alone in the app clone on `app_default_branch` (the story's worktree is gone after its merge). The story goes back to `done`. A rerun of the report then lists it as `answered`, and the run goes on to the gate.
- **A factory reopen is not an owner answer:** its findings reach the writer as the round's `revision` only, and neither stage-4 bundle has `owner_answers` for it.
- **Order within a new round:** story row `needs_rebuild`, then the reopen, then the round file. A story with no lock raises `ReopenError` after its row changed; the rerun finishes the round once the cause is fixed.
- **Left for E4-S2-T5:** the FT-01 input-pack harness still passes `reopen=False`, since a round has no fix task yet. A later no-go reopen of a story that already had a rebuild round would pick the `-r<n>` branch again; E4-S2-T5 must handle that.
- The stage-4 test is in `tests/unit/test_reopen_tests.py`, which holds the locked-story fixtures (importing them into `test_review_tests_node.py` would be circular).

## Addendum, 2026-11-30: E4-S2-T5 built (Claude, flag if wrong)

- **When the fix task appears.** A new round adds `<story>-R<n>` when it is planned at stage 7 (`plan_rebuild` → `jira.importer.add_rebuild_task`): `plan.json`'s `rebuild` list and a `pending` row. Stage 5 runs it only after stage 4 has re-locked the tests. `rebuild_update` joins it to the story's `task_keys` and the run state's `tasks`, and drops the story's `review_status`, `pr_url`, and `fix_status`, which belong to the first, merged pull request.
- **Its fields, where the design left room:**
  - `tests`: only the ACs' plain tags. A plain tag already selects every slice of its AC, so adding the unit slices would run the same tests twice.
  - `id`: `rebuild-<n>`, so the commit subject is `<story>-R<n> rebuild-<n>: Fix after an independent check: AC-xxx`.
  - `risk`: `high` when none of the tasks carrying the ACs has a risk (only test fixtures lack one).
  - `layer`: the carrying tasks' layer when they share one, else none.
- **`rebuild` is in every bundle of the fix task,** not only the research note's: the planner and implementer need the same facts, and they hold no HS ID or scenario words.
- **"Must fail first"** means at least one of the task's tests does not pass in the baseline run. A failing check (lint, types) alone does not count.
- **The round's lifetime.** `current_round` is the story's latest round whose pull request (`<story>-r<n>`) is not merged. Stages 4 to 6 and the harnesses' stage 5 use `story_worktree`, which puts the story on that round's branch while it is set. After the merge it is unset, so a later no-go reopen behaves as before (decision 0091) and never picks the merged `-r<n>` branch again.
- **The second pull request** lists only the fix task. Stage 6 picks it by the current round; evidence picks each story's newest one (`pr.latest_pr`). A round whose pull request is not merged yet makes the evidence pack incomplete ("pull request not merged").
- **Supporting changes:** session names and traceability accept the `-R<n>` key (traceability only with `RunPlan.full_plan()`); `JiraProgress` writes nothing for its events; `PlanApprovalGate.task_id` reads a task row added after the gate was made (the run's gate is kept per run).
- **FT-01 input-pack harness:** `reopen=True`, and the staging stage returns `rebuild_update`. An open rebuild escalation is answered with `answer_rebuild_escalation`, then the run resumes at `staging`.
- **Fault test** (`test_hidden_scenarios.py::test_a_failed_scenario_rebuilds_its_story_once`): the smoke executor's AC-003 tests pass only when `convert.py` names BR-02's check. The fix that restores the check passes HS-02 on the new `main`. The comment-only fix passes its tests, fails HS-02 again, and escalates `rebuild_rounds`.
