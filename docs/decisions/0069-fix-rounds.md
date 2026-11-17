# 0069 · Fix session and fix round counting

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.6, §7.10, §7.16 and the build plan's E3-S5-T2; every item is "flag if wrong", decision 0056)
- Task: E3-S5-T2
- Brief sections: 7.6, 7.10 (and 7.8 for the record)
- Builds on: decisions 0032 (guards), 0037 (records), 0063 (test lock), 0066 (cites), 0067 (task commits), 0068 (code reviewer)

## Context

A code-review round that ends `changes_requested` (decision 0068) needs a fix session: "one round of review findings", with the same permissions as implementation (§7.6). §7.10 counts fix rounds as attempts ("builder and reviewer disagree for 3 rounds" → `STUCK-RETRY-LIMIT`).

## Decision

1. **Code.** `factory.agents.fixer`: `FixReport`/`FixAnswer`, `check_fix_report`, `fix_tools`/`check_fix_tools`, `fix_policy`, `outside_files`, `fix_bundle`, `fix_commit_message`, `fix_story_code` → `FixRound`, `fix_round_for`, `committed_fix_rounds`, `read_fix`, `escalation_for`, `fix_escalation_id`. Nodes in `factory.graph.nodes`: `make_fix_node` (one fix round per story whose latest review asked for changes) and `make_verify_code_node` (review → fix → review until clean or escalated). The two review/fix nodes share `_escalate_story`. Prompt `src/factory/agents/prompts/fix.md`. `read_pull_request(..., base=, head=)` reads a given round's PR.
2. **The cap.** Up to `limits.attempts_per_check` (3) fix rounds run. The review after the third, if it still has important findings, escalates the story with `STUCK-RETRY-LIMIT`, `details.limit: fix_rounds`, and no fourth session starts (a `fix-4.json` with no sessions holds the stop). This follows the plan's done-when, "after 3 fix rounds the story escalates". The other reading, escalating at the third `changes_requested` review after two fixes (as the critic's revise cap counts verdicts), was not chosen. No new config key: §7.10 says fix rounds count as attempts.
3. **Counting from files.** Fix round `k` answers one review round. `fix_round_for(review_round)` finds it in the saved round and session files, else gives the next number; the count is the number of `committed` fix rounds. There is no counter in the run state, so reruns and crashes cannot double-count. The fix's commit moves `HEAD`, so the next review is a new review round by itself.
4. **Permissions as implementation.** `Role.FIX` on its tier (`cheap`), the implementer's tools (`terminal`, `file_editor`, `glob`, `grep`; every one guarded). The editable files are the pull request's changed code files (`pull_request.files` of the reviewed round). Every finding's `file` is one of them, and a finding with `file: null` still has a defined scope. `fix_policy` = `story_policy(config, Role.FIX, plan_files=files)`: tests locked, test runs blocked. Code check after the session: a changed file outside them (git's diff and `files_changed`) → `STUCK-POLICY` (`details.files`), no retry, nothing committed. A guard block → SAFETY or POLICY; a rewritten branch → `STUCK-POLICY` (`history-rewritten`).
5. **Bundle** `bundles_dir/<story>.fix-<k>.json` (`factory-code-fix-bundle/1`): the story bundle (as the reviewer's, without `required_tests`, `test_plan`, `revision`), `engineering_rules`, `pull_request` as the reviewed round saw it, `editable_files`, `fix_round`, `review_round`, and `findings` = the round's **important** findings with their IDs. Minor ones are left out: they do not block the merge, and leaving them out keeps the fix small.
6. **Structured report.** The brief lists structured output for four roles, not the fix session. A report is added so that "address each finding by ID" is checked in code: `FixReport = {answers: [{finding, cites, change}]}`, exactly one answer per important finding, no other ID, every cite a spec ID or an engineering rule (`cites_known`). A finding the session disagrees with goes to `raise_question`, not to an answer.
7. **Failed tries.** A session that is not `done`, has an invalid report, or changes none of the editable files gives a `fix_invalid` event and a new session. A failed session's edits stay in the worktree for the next one. After `limits.attempts_per_check` sessions in one round the story escalates `STUCK-RETRY-LIMIT` (`details.limit: attempts_per_check`).
8. **The commit** is the orchestrator's, as for tasks: `commit_task(base=<reviewed HEAD>, plan_files=editable files)`, which folds any commits the session made. Message: `<story-key> fix round <k>: address code review round <r>`, then `Addresses:` the finding IDs, `Cites:` their cited IDs, and `Session:`. The subject starts with the story key, for the traceability check (E3-S6). Saved as `fix-commit-<n>.json` (also when nothing was committed); a crash after git committed is found by `commit_task`'s same-message check. The SHA goes into the record's `verified.commit` and a `fix_committed` event.
9. **Files** under `code_review_dir(run, story)`: `fix-session-<n>.json` (numbers count across rounds; record `<run>/<story>/-/fix/<n>`), `fix-commit-<n>.json`, `fix-<k>.json` (`factory-code-fix/1`), written last. A saved round is returned at once, with no record or cost sent again.
10. **Escalation** as the review node: one story-level row `fix_escalation_id(run, story, k)`, story row and state `escalated`, `code_fix_escalated` once, `on_escalation` on every run of the node that escalates.
11. **State.** `StoryState.fix_round`, `fix_status` (`committed` | `escalated`), `code_fix` (the round file). `review_status` stays the last review's.
12. **The loop.** `make_verify_code_node` runs the review node, then the fix node for stories with `changes_requested`, and repeats while a fix committed, at most `attempts_per_check + 2` passes. It is the stage-6 review part that E3-S7 wires in front of the merge.
13. **Watchdog.** `fix_session_started` is not progress (`watchdog.FIX_STARTED_EVENT`).

## Not done here

- The fix session does not run the story's tests. The merge (E3-S7-T2) requires every test to pass, so a fix that breaks a test is caught there. Routing that failure back to a fix round is E3-S7-T2's to decide.
- Questions the fix session raises (`raise_question` files) are not imported here, as for the code reviewer. The builder-container wiring (E3-S7-T3/E4) imports them.
- The builder executor must use `fix_tools()` and `fix_policy()` for this role.
- A story reopened after merge (hidden-scenario failure or no-go) keeps its fix-round count. Resetting it is left to the reopen task.
