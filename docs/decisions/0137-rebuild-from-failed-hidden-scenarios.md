# 0137 · A failed hidden scenario rebuilds its story: tests first, then a fix, once

- Date: 2026-11-30
- Status: Accepted (design). The owner chose the four points below on 2026-11-30, each Claude's recommendation. Claude chose the mechanics (flag if wrong). Not built yet: plan change E4-S2-T4 and E4-S2-T5.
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
