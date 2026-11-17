# 0068 · Code reviewer session

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §7.6, §7.8, §7.11, §7.16 and the build plan's E3-S5-T1; every item is "flag if wrong", decision 0056)
- Task: E3-S5-T1
- Brief sections: 7.6, 7.16 (and 7.8, 7.11 for the record and the metric)
- Builds on: decisions 0037 (records), 0044 (stop codes), 0047 (watchdog), 0062 (test reviewer), 0066 (critic cites), 0067 (task commits)

## Context

Stage 5 leaves one factory commit per task on the story branch (decision 0067). The pull request itself is opened later (E3-S7-T2), the fix session is E3-S5-T2, and the merge is E3-S7-T2. This task adds the reviewer that sits between them: one fresh, read-only session per review round that writes findings, and the routing from them.

## Decision

1. **Code.** `factory.agents.code_reviewer` holds the reviewer (as `test_reviewer` does for stage 4): `CodeReview`/`CodeFinding`, `check_code_review`, `route_findings`, `next_code_step`, `PullRequest`/`read_pull_request`, `review_bundle`, `review_story_code` → `CodeReviewRound`, `review_round_for`, `escalation_for`, `code_review_escalation_id`, `review_tools`/`check_review_tools`, `review_policy`. The stage node is `factory.graph.nodes.make_review_code_node` (stage `verify_merge`). The prompt is `src/factory/agents/prompts/code_reviewer.md`. `graph.worktree` gains `head_branch`, `merge_base`, `commits_between`, `diff_between`; `FactoryConfig.code_review_dir(run, story)` = `runs/<run>/review/<story>/`; `BundleBuilder.engineering_rules()` is public; the critic's cite check is public as `rpi.critique.cites_known`.
2. **"The pull request" before there is one.** The story branch from `merge_base(app_default_branch, HEAD)` to `HEAD`: branch, base, head, commits (SHA and subject), the changed files, and the diff. The live PR (E3-S7-T2) will hold the same commits, so the review does not wait for it.
3. **Locked tests are named, not diffed.** Changed files under the test paths go into `pull_request.test_files` by name only and may not be named in a finding: they were reviewed in stage 4 and are locked, and the fix session cannot change them, so a finding on them could never be fixed. `pull_request.files` are the other changed files, and `diff` is their diff, cut at `MAX_DIFF_CHARS` = 200 000 characters with `diff_truncated: true` (the reviewer reads the rest with its tools).
4. **Fresh.** The bundle is the test writer's story bundle (story, tasks, AC and BR text, design sections) without `required_tests`, `test_plan`, or `revision`, plus `engineering_rules`, `round`, and `pull_request`. Nothing from an earlier session or round, not even an earlier round's findings: each round reviews the current code against the spec. A rerun of an invalid review gets the same bundle (as decision 0066 item 4).
5. **Findings, no verdict.** `CodeReview = {findings: [{severity: important|minor, cites: [..], file: str|null, text}]}`. There is no approve field: "never approve own work" is met by letting code decide. `route_findings`: any `important` → `fix`, else `merge` (an empty list too). The factory numbers findings `R<round>-F<n>`, so the fix session can answer each by ID.
6. **Checks.** `done` with output; schema; every cite is a spec-index ID or an engineering rule (`cites_known`, the critic's rule); `file`, when set, is one of `pull_request.files`. A failure is an invalid review: a `code_review_invalid` event, then a fresh session, up to `limits.attempts_per_check` sessions per round, then `STUCK-RETRY-LIMIT` (`details.limit: attempts_per_check`).
7. **The metric.** A finding whose cites hold no spec ID (an empty list, or engineering rules only) is valid; the round lists its ID in `uncited`, the clean/changes event carries `uncited_findings`, and one `review_findings_uncited` event per round with any (`{round, count, findings}`) is the §7.11 metric "reviewer findings citing no requirement". It is not refused because the plan asks for a counter, and a rule-only finding can be right; the prompt tells the reviewer each one is counted.
8. **Read only, three layers.** `review_tools()` = the researcher's read-only set (`read_file`, `list_directory`, `glob`, `grep`); `review_policy` makes nothing editable; any file the session changed (git's diff plus `SessionResult.files_changed`) stops the round with `STUCK-POLICY` (`write_violation`), no retry. A guard block stops it with `STUCK-SAFETY` or `STUCK-POLICY` (`from_guard_blocks`, SAFETY first).
9. **Rounds.** A round reviews one `HEAD`. `review_round_for(run, story, head)` = the last saved round if it reviewed this `HEAD`, else the next number, so the node is repeat-safe and the re-review after a fix's commit (E3-S5-T2) is a new round without a counter in the state. Session numbers count the story's reviewer sessions across rounds (`session-<n>.json`; record `<run>/<story>/-/code_reviewer/<n>`). `round-<r>.json` (`factory-code-review/1`) is written last; a crash before it reuses the saved sessions, and each record and cost is written once per session. The fix-round cap (3 rounds → `STUCK-RETRY-LIMIT`) is E3-S5-T2's.
10. **Escalation.** As stage 4 (decision 0062): one story-level open `escalations` row, ID `code_review_escalation_id(run, story, round)`, story row and state `escalated`, `code_review_escalated` once, `on_escalation` on every run. The row writer is now shared (`nodes._record_story_escalation`).
11. **Which stories.** Not `escalated`/`done`, and `ready(state, story)`, default `all_tasks_done` (every task of the story `done` in the run state). The stage-5 node that sets tasks done in the state is still a stub (E3-S7-T1 wires it), so the seam lets that wiring decide.
12. **State.** `StoryState.review_round`, `review_status` (`clean` | `changes_requested` | `escalated`), `code_review` (the round file).
13. **Tier and records.** `ModelSpec.for_role(config, Role.CODE_REVIEWER)` (moderate, `claude-sonnet-5-5`, in both configs). Each session's §7.8 record goes to `database_record_sink` by default, with `verified.commit` from the worktree when the session committed (which also stops the round).
14. **Watchdog.** `code_reviewer_session_started` is in `NOT_PROGRESS_EVENTS` (decision 0047).

## Not done here

- The smoke harness does not run the review yet: its stage-5 runs do not mark tasks done in the run state. E3-S7-T1/T2 wire the stage graph end to end.
- The builder executor (still a stub) must use `review_tools()` and `review_policy()` for this role.
