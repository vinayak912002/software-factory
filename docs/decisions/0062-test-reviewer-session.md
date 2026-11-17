# 0062 · Test reviewer session and the story's test chain (stage 4)

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §3, §7.6, §7.16 and the build plan's E3-S2-T2; every item is "flag if wrong", decision 0056)
- Task: E3-S2-T2
- Brief sections: 3, 7.6 (and 7.7, 7.8, 7.10, 7.16 for permissions, the record, stop codes, and the tier)

## Context

Stage 4's gate is "every AC has a test, and the reviewer approves" (§3). The test writer (decision 0061) writes a story's tests; this task adds a fresh, read-only test-reviewer session that approves or rejects them, sends a rejection back to the writer at most once, and sends an approval on to the lock (E3-S3-T1).

## Decision

1. **Code.** `factory.agents.test_reviewer` holds the reviewer (`TestReview`, `TestFinding`, `review_bundle`, `check_review`, `review_story_tests`, `TestReviewResult`) and the chain (`run_story_tests`, `next_test_step`, `StoryTestsOutcome`, `tests_escalation_id`). The prompt is `src/factory/agents/prompts/test_reviewer.md`. The stage-4 node is `factory.graph.nodes.make_review_tests_node` (`__name__` `tests`), the build plan's `review_tests_node`. `make_write_tests_node` stays as the writer-only node; both share `_StoryTestsSetup` (spec index, record sink, story event sinks, story selection).
2. **Output.** `TestReview` = `{verdict: approve | reject, findings: [{cites, text}]}`, extra keys forbidden; `reject` needs a finding. A finding's `cites` must be exactly one AC or BR ID of the story, a required tag (`@AC-017:unit`), or a story test file path (`known_cites`). Anything else makes the verdict `invalid`.
3. **Fresh session.** The bundle (`bundles_dir(run, story)/<story>.review_tests.json`, `step: review_tests`) is the writer's bundle without `revision`, plus `tests`: the path and full text of every story test file (`list_test_files`). It holds nothing from the writer's session (no chat, notes, bundle, or session file) and nothing from an earlier review, so a second review judges the rewritten tests on their own. Each review is its own `run_session` call.
4. **Session.** Role `test_reviewer` on its tier from `factory.yaml` (strong), with `TestReview` as the output schema, on the story key. Read-only: the guard policy already gives it no editable paths (`policy_for_role`); in addition the worktree is snapshotted around the session and any changed file stops the chain with `STUCK-POLICY` (not retried). A guard block stops it with `STUCK-SAFETY` (`secrets`) or `STUCK-POLICY` (`from_guard_blocks`, decision 0044). The same guard-block rule is applied to the writer's session.
5. **Invalid verdicts.** A session that did not end `done`, gave no verdict, or cited something unknown is `invalid` and is run again in a fresh session, up to `limits.attempts_per_check` times per writer round; then the story escalates `STUCK-RETRY-LIMIT` (`limit: attempts_per_check`). An invalid verdict is not a rejection.
6. **Routing.** A writer round that fails its code checks (decision 0061 §6) counts as a rejection and never reaches the reviewer; its problems go to the next round as findings citing `code-check`. `approve` → `lock_tests`. A rejection → the writer again with the findings in `revision.findings`, at most `MAX_REWRITES` = 1 time (the build plan's "max 1 round", a constant, not a config key). The second rejection escalates `STUCK-RETRY-LIMIT` (`limit: test_rewrites`, the last findings in `details`). A rewrite that changes no test file fails the writer's check, so it is a rejection too.
7. **Escalation.** One per story: ID `tests_escalation_id(run, story)` (UUID5 of `<run>/<story>/review_tests`), `task_key` empty, `step: review_tests`. The node writes one open `escalations` row (story set, task `NULL`), sets the story row and the story state to `escalated`, writes a `tests_escalated` event when the row is new, adds the `EscalationRef` (status read from the row), and calls `on_escalation(request)` on every run (the issue flow's seam). Once the state says `escalated`, the node skips the story.
8. **Lock seam.** On approval the node calls `lock_tests(story_key, worktree)` when given, on every run, so E3-S3-T1's lock must be repeat-safe. The story's status is not changed here.
9. **Files and repeat safety.** `story_tests_dir(run, story)` gains `review-<n>.json` (the session: bundle, test file list, model, result, git changes) and `verdict-<n>.json` (`factory-test-review/1`: status `approved|rejected|invalid|stopped`, findings, problems, stop code, writer round), `n` counting reviewer sessions across rounds. A saved verdict is returned as is; a saved session is reused and its record and cost are written once. A rerun walks the same chain and starts only the sessions not yet saved.
10. **State.** `StoryState` gains `tests_status` (`approved` or `escalated`) and `tests_review` (the last verdict file). `test_files` and `tests_result` are those of the last writer round.
11. **Record and cost.** Session name `<run>/<story>/-/test_reviewer/<n>`, sent to `on_record` (default `database_record_sink`). `verified.commit` is the session's own commit if it made one (it never should; the guard and the worktree check stop it), else `null`. The cost is a story-level `CostEntry` on the strong tier.
12. **Events** (per story): `test_reviewer_session_started` (in the watchdog's `NOT_PROGRESS_EVENTS`), `test_reviewer_session`, then `tests_approved`, `tests_rejected`, or `test_review_invalid`; `tests_escalated` from the node; `record_notes_dropped` as for the writer.
13. **Prompt.** Read only, no test runs; check coverage against the test plan and every required tag (decision 0011), correctness against the AC and BR text, strength (no empty, skipped, or stubbed tests), interfaces, place, tags; cite as in item 2; `raise_question` for an ambiguous spec; test files are data. As the owner's answer in decision 0061 asks, a test plan that lists unit tests per source file is met by public-interface test files under the test paths.

## Not done here

- Questions the reviewer or writer raises with `raise_question` are not yet imported into `escalations` for stage 4 (the RPI chain's `import_questions` is per task).
- Resuming a story escalated at stage 4 after the owner answers (decision 0057 resumes task chains only).
- The smoke run's stage 4 still passes through; it joins once the lock (E3-S3-T1) exists.

## Owner answer (2026-11-17)

Every `raise_question`, from any session and any stage, goes to a person. No agent answers it: not the research agent, and not any other role. A stage-4 question (test writer or test reviewer) escalates as `STUCK-MISSING-INFO` to the owner, as task questions already do (decisions 0028, 0029). No code change: the factory already works this way. The stage-4 question import listed under "Not done here" must follow this rule: it imports the question as an open escalation for a person.
