# 0061 · Test writer session (stage 4, first step)

- Date: 2026-11-16
- Status: Accepted (Claude's design inside brief §3, §7.4, §7.6, §7.7, §7.8, §7.16; every item is "flag if wrong", decision 0056)
- Task: E3-S2-T1
- Brief sections: 3, 7.4, 7.6, 7.16 (and 7.7, 7.8 for paths and the record)

## Context

Stage 4 writes each story's tests before any RPI run. The test plan is written per story, follows the pack's test plan, and must pass a review (E3-S2-T2) before the tests are locked (E3-S3-T1). This task builds the first step: one test-writer session per story, a node that runs it, returns the written paths, and is repeat-safe, and the session's §7.8 record.

## Decision

1. **Code.** `factory.agents.test_writer` holds the step: `StoryTestSpec`, `required_test_ids`, `find_test_plan`, `story_bundle`, `check_story_tests`, `write_story_tests`, and `StoryTests`. `factory.graph.nodes.make_write_tests_node(config, session_factory, runner_for, *, index=, on_record=, on_cost=, on_event=, tracing=)` is the stage-4 node (`__name__` `tests`); E3-S2-T2 adds the review to it. The prompt is `src/factory/agents/prompts/test_writer.md`.
2. **The test plan.** The pack's test plan is the single `build-input/` file named `NN-test-plan.md` (`05-test-plan.md` in the smoke pack, `08-test-plan.md` in the real pack). None or more than one raises `TestWriterError`. The build plan's `12-test-plan.md` is read as "the pack's test plan", not as a fixed name.
3. **What a story needs.** The story's ACs are its tasks' ACs, in plan order. The required tests are one plain `@AC-xxx` per AC, then every `@AC-xxx:<slice>` a task lists (decision 0011). An AC or BR the pack lacks (drift, decision 0060) is left out of the bundle and of the required tests; the rest of the story is still written.
4. **Bundle** (`bundles_dir(run, story)/<story>.write_tests.json`, `factory-bundle/1`, `step: write_tests`): the story; its tasks (goal, layer, files, test IDs); `required_tests` (`tag`, and `name_contains` = the test runner's `filter_name`, decision 0033); the exact text of the story's ACs, then the BRs its tasks cite; the whole test plan; the design sections that name a task file or one of those IDs (the same selection as task bundles, `BundleBuilder.design_sections`); `test_paths` (the guard's `DEFAULT_TEST_PATHS`); and `revision.findings` on a later round. Never other stories, `holdout/`, or the full pack.
5. **Session.** Role `test_writer` on its tier from `factory.yaml` (moderate). `run_session(Role.TEST_WRITER, bundle, <story key>, model, None)`: no structured output, because the files are the output; the `finish` call carries `agentNotes` only. The worktree is snapshotted around the session, so the changed files come from git.
6. **Checks, in code.** A round fails (`status: failed`, `problems`) when the session did not end `done`, changed a file outside the test paths, changed no test file, or when the story's test files (every file under the test paths, so a later round builds on earlier ones) lack a required tag or its `name_contains` text. `@AC-001` is satisfied by `@AC-001:unit`; `@AC-017:unit` is not satisfied by `@AC-017:unit_io`. A failed round is reported (`tests_check_failed` event) and not escalated here: E3-S2-T2 routes it, with the reviewer's rejection, back to the writer or to an escalation.
7. **Commit.** After a `done` session the orchestrator commits the changed test-path files alone on the story branch (`commit_paths`), message `<story>: tests from test writer session <n>`. Files outside the test paths are never committed. A failed session commits nothing. The commit goes into the record's `verified.commit`; if the session committed itself, or the commit already exists on a rerun, it is the newest commit touching those files.
8. **Files and repeat safety.** `config.story_tests_dir(run, story)` = `runs/<run>/tests/<story>/` holds `write-<n>.json` (the session: bundle path, model, result, git changes, as RPI session files) and `result-<n>.json` (`factory-story-tests/1`: status, files, commit, problems, session name, session file). A saved result is returned as it is. A saved session is reused, and the commit, record, and cost are each written once. The node skips stories whose state is `escalated` or `done`, and stories with no required tests.
9. **State.** `StoryState` gains `test_files` (app-relative paths of the round's test files that exist) and `tests_result` (the result file, relative to `workspace_root`). The story's status is not changed here.
10. **Record and cost.** Session name `<run>/<story>/-/test_writer/<n>`. The record goes to `on_record` (default `database_record_sink`), so later task bundles get it through `database_handoff_lookup` as a story-level record. The cost goes to `on_cost` as a story-level `CostEntry`. Notes that name a test tag fail the §7.8 check, because no test has run; the prompt says not to.
11. **Events** (per story, default `database_event_sink` with the story's ID): `test_writer_session_started`, `test_writer_session`, then `tests_written` or `tests_check_failed`; `record_notes_dropped` when notes fail the record check. The start event is in the stall watchdog's `NOT_PROGRESS_EVENTS`, as the RPI start event is. The Jira tracker ignores events without a task.

## Not done here

- The smoke run's stage 4 still passes through. The test writer joins it once the reviewer (E3-S2-T2) and the lock (E3-S3-T1) exist, so the smoke counts change once.
- The real pack's test plan lists unit tests per `src/*.rs` file (Rust's in-source `#[cfg(test)]` style).

## Owner answer (2026-11-17)

Tests are written only under the test paths (option A). In-source test modules are not allowed, because the test lock works on whole paths, and a test inside a file the implementer edits could not be locked. A pack's unit tests are written as test files under the test paths, against the code's public interface. The prompt says so (step 4). No guard or lock change.
