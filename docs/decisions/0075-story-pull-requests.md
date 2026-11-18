# 0075 · One pull request per story, merged only after the definition of done

- Date: 2026-11-18
- Status: Accepted. The owner chose the FT source, the real-run cap, and live mode (below); the rest is Claude's, "flag if wrong" (decision 0056)
- Task: E3-S7-T2
- Brief sections: 7.8, 7.10, 7.13

## Owner decisions

1. **FT-04, FT-05, FT-06 follow the pack's `factory-tests/FT-xx.md`**, as decision 0058 did for FT-02/03/08/09. The plan's text (an AC with no task; an unapproved package; an injected instruction) is replaced. Those scenarios are covered elsewhere: the plan check's uncovered-AC drift, the package guard (decision 0032), and `STUCK-SAFETY` from questions and guard blocks (decision 0044).
2. **Live mode is built and tested only against `tests/unit/fake_github.py`.** Nothing is pushed to GitHub in this task.
3. **The real-agent smoke build** runs at the end of the task and stops after 30 sessions (`SESSION_CAP`), because crowllm reports no price (decision 0074), so the budget stop may never fire.

## Design (Claude; flag if wrong)

1. **Progress file** (`factory.records.render`): `docs/progress/<story-key>.md` in the app repository. It holds the story-level records first, then each task's records in plan order. Records are found by exact story and task row IDs (`get_records`) and shown as stored, so a trimmed record shows only `commit`, `filesChanged`, and `followUps`. Agent notes are marked "(agent)", and newlines in notes are folded so a note cannot start a heading. Rendering is a pure function, so the same records give the same bytes. The orchestrator commits only this file, with subject `<story>: handoff records`, so traceability links it. A rerun makes no commit. `runs/<run>/records/` (§7.13) is not used; the committed file is the rendered copy.
2. **The pull request** (`factory.release.pr`):
   - Title: `<story> <summary>`. Body: story ID, the AC IDs of the story's tasks, one line per task (key, summary, ACs), and the progress file path.
   - Dry run: the file is `runs/<run>/github/prs/<story>.json` (`factory-pull-request/1`), keyed by the story key.
   - Live: push the branch, reuse an open or merged pull request for the same `head`/`base`, else create one. The file then records `github: {repo, number, url}`. An existing file is returned unchanged.
   - The base must be `app_default_branch`.
3. **Live push credentials:** `GITHUB_TOKEN` goes to `git push` as an HTTP auth header through git's environment config (`GIT_CONFIG_COUNT`/`KEY_0`/`VALUE_0`), never on a command line or in a file. Failures raise `GithubUnavailableError` (`STUCK-PERMISSION`) without the token. **This touches secrets; please confirm before the first live run.**
4. **The merge gate** (`check_merge_gate`), checked at the worktree's `HEAD`:
   - review: the latest round is `clean`, its `head` is an ancestor of `HEAD`, and only the progress file changed since then;
   - tests: at least one run, and every test and check passed. The node's default (`story_test_runs`) runs every task of the story on `HEAD` in the builder container, label `merge-<head12>`;
   - traceability: `check_traceability` from `merge_base(app_default_branch, HEAD)`, scoped to the story.

   A failed gate escalates the story as `STUCK-POLICY` (the brief's table has no row for it; "merge only after the definition of done" is a policy). The reason lists the gate's problems.
5. **Merge:**
   - Dry run: `git merge --no-ff` of `HEAD` into `app_default_branch` in the app clone, subject `<story>: merge <branch>`. Nothing is pushed. The clone must be on the default branch with no tracked changes.
   - Live: `PUT .../pulls/<n>/merge` at that SHA (method `merge`), then fetch and fast-forward the clone. A pull request already merged on GitHub is not merged again.
   - A conflict aborts the merge and escalates `STUCK-CONFLICT`. Escalation IDs are per `HEAD` (`merge_escalation_id`).
   - The pull request file records `merged`, `merge_commit`, `merged_at`, and the last gate.
6. **Cleanup** (`cleanup_worktree`): only when the worktree's `HEAD` is merged into the default branch and no tracked file is changed. Untracked leftovers (caches, logs) are removed with `--force`. The branch is kept. An absent worktree is a no-op (`False`).
7. **The node** (`make_merge_node`, and `make_verify_merge_node` = review loop + merge) handles stories reviewed `clean` that are not `escalated` or `done`. Events: `story_pr_opened` when the state has no `pr_url` yet, and `story_merged`; both are the Jira tracker's story events (decision 0059). Then: worktree removed, story row and state `done`, `pr_url` = the GitHub URL or the file's workspace-relative path. A story whose pull request file already says merged (a crash after the merge) only gets the cleanup, `done`, and the merged event.
8. **Smoke harness:** stage 5 now skips the run plan's drifted tasks (`RunPlan.drifted_tasks()`), as a scheduler must for FT-05. An escalated task that is not drifted still runs its chain again (FT-09's resume). `context_extras` may now supply `plan_approval`.
9. **FT adaptations:** FT-04 renames `BR-02` to `BR-02A`, because the smoke pack has three rules. FT-05 puts `AC-999` on SMOKE-4, so SMOKE-3 is the unrelated task that keeps building. FT-06 uses the smoke pack's `07-autonomy-policy.md`. FT-05's corrected run uses a fresh workspace (see the open point below).
10. **Pre-answered approval:** the full build writes closed `plan-approvals/<task>.plan-<1..3>.json` files with the owner's `pass` before the run, so the real `PlanApprovalGate` reads it and no person acts during the run.

## Open point

A second run of the same story in the same workspace fails while the first run's worktree still holds `story/<id>-<slug>` (`WorkspaceError: branch ... already checked out`). The branch name has no run ID. Cross-run reuse is not in this task's scope; it matters once a corrected plan is rerun without cleaning the workspace.
