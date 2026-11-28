# 0116 · A run starts from an app repo no other run built in; PRs are matched by run

- Date: 2026-11-28
- Status: Accepted. The owner chose to reset `factory-test` and to add this guard. Claude chose the details; flag if wrong.
- Task: E4-S4-T2
- Brief sections: 7.1, 7.13
- Changes:
  - `jira/importer.py` (`other_runs_in_history`; `commit_plan_to_app` refuses a used app repo with `PlanImportError`);
  - `graph/nodes.py` (stage 3 calls it inside its `try`, so the run ends `failed`);
  - `graph/worktree.py` (`commit_subjects`);
  - `release/pr.py` (`run_line`; the PR body has `Run: <run-id>`; `_find_pull` reuses only this run's pull request);
  - tests: `test_import_plan_node.py` (+2), `test_pr_creation.py` (+1, 1 changed).

## Context

FT-01 run 7 (`c30fa030-…`) used the live app repo `vinayak912002/factory-test` (`github.dry_run: false`).
- Run 6 had merged its TLDR-2 story into that repo's `main` on 2026-11-27, at `8f4e29f`.
- Run 7 cloned that `main` and built on it. Its baseline already had run 6's `src/cli.rs`, `Cargo.toml`, and the rest, so TLDR-4's tests passed before any work (the case of decision 0115).
- Both runs name the story branch `story/TLDR-2-crate-scaffold-and-command-line-entry`. `create_story_pr` reuses an open or merged pull request for the branch, so run 7 took run 6's merged pull request as its own merge.
- The stage-6 cleanup then refused the worktree: `HEAD 5814f5d… is not merged`.

Run 7 is therefore not a fresh FT-01 run.

## Decision

- **Fresh app repo.** Before stage 3 commits `plan/plan.md`, it reads the app clone's history.
  - A `Plan: import Jira project … for run <id> (…)` commit for another run ends the run `failed`, with `plan_import_failed` naming that run.
  - The run's own plan commit (a rerun) is allowed.
  - Other content in the app repo (an existing codebase) is not refused. Only another run's work is.
- **Pull requests are matched by run.** Every factory pull request body has the line `Run: <run-id>`. A live pull request is reused only when its body has this run's line, so another run's open or merged pull request is never taken as this run's.

## The owner's reset of `factory-test` (applied by Claude)

Before:
- `main` = `8f4e29ffb8edc74c90b55071f2a29d564691fab8`, run 6's merge;
- `story/TLDR-2-crate-scaffold-and-command-line-entry` = `5814f5d3d75689797857661974f5267ede00e633`, run 7's push.
- No branch protection, and no open pull requests.

After:
- `main` = `29bf1122290b3a8bd227c0b600da62d7d7302789`, the initial empty commit;
- the story branch is deleted.

Issues #1–#17 and the closed pull requests are kept.

To undo, point `main` at `8f4e29f` again. The commits are still in GitHub's history and in local clones.

## Run 7

Run 7 is ended. It found decision 0115, then this decision. Its open escalation rows stay. A fresh run 8 starts on the reset repo.
