# 0143 · Fewer escalations the factory causes itself, and run 9's pack answers in the pack

- Date: 2026-12-02
- Status: Accepted. The owner asked for "the factory to run smoothly and give a finished product at the end with minimal escalations", and chose these five fixes from run 9's review ("implement the fixes"). The mechanics are Claude's; flag if wrong.
- Task: E4-S4-T2 (follow-up: "fix what the run finds")
- Brief sections: 7.6, 7.7, 7.10, 7.15
- Changes:
  - `rpi/schemas.py` (`ImplementationPlan.already_satisfied`), `rpi/plan.py` (`check_plan_structure(..., baseline_passed=, rebuild=)`), `rpi/nodes.py` (`after_approval`, `satisfied_run`), `graph/builder.py` (`RPI_ROUTES`: `critique` and `await_plan_approval` may go to `test_run`), prompts `planner.md` and `critic.md`;
  - `config.py` (`limits.test_rewrites`, `TEST_REWRITES_DEFAULT` = 2), `agents/test_reviewer.py` (`MAX_REWRITES` = 2, `next_test_step(..., max_rewrites=)`), `factory.yaml.example`;
  - `escalation/stop_codes.py` (`HYGIENE_GUARD_RULES` adds `outside-plan` and `dynamic-path`), prompts `implementer.md`, `test_writer.md`, `fix.md`;
  - `escalation/diagnosis.py` (`stage_read_only`, `read_only_paths(bundle)`, `bundle_files_dir`), `agents/container_executor.py` (`prepare` stages `<bundle>.files/`), prompt `diagnosis.md`;
  - the pack (`examples/tldr-py-to-rust`, git-ignored) and its Jira generator: see "The pack" below and decision 0022's addendum;
  - `docs/user-manual.md` §8.1, §8.2, §10, §12;
  - tests in `test_implement_session.py`, `test_review_tests_node.py` (and the stage-4 tests that pin a limit of 1), `test_stop_codes.py`, `test_diagnosis.py`, `test_container_executor.py`.

## Context

Run 9 (`e8c06681-…`) reached a `go` with about 41 escalations. About half of the ones the progress log names were the factory's own:

- **#77, #78:** the planner found TLDR-22's and TLDR-23's work already done and its tests passing at the baseline. It had no way to say so, so it raised a question. Decision 0115 already closes a task whose implementer changes nothing while the tests pass, but a planner cannot reach that path.
- **#67, #71, #76:** a story's tests were rejected twice. Build plan E3-S2-T2 allows one rewrite, so the second rejection escalated. Each time the findings were small and valid, and the owner's answer was "fix exactly them".
- **#59, #75:** an edit-guard block alone escalated the task: a scratch copy `src/lib.rs.new` (`outside-plan`) and a `for f …; do … > "$f"` loop (`dynamic-path`). The block had already stopped the write, and nothing else was wrong.
- **#111:** the diagnosis session read nothing. Its bundle named the evidence folders by Windows host path, and those paths do not exist in the builder container.
- **Pack gaps** that run 9 answered (#61, #62, #63, #70, #72, #73, #77, #80, #111, #112) would be asked again by a fresh run.

## Decision

1. **The planner can say "already done".** `ImplementationPlan` gains `already_satisfied` (default `false`).
   - The structure check refuses it unless `tests-baseline.json` passed, and it always refuses it for a rebuild task (decision 0137: a rebuild task must change code).
   - The critic checks the claim (prompt check 6), and the owner checks it for a high-risk task.
   - Once approved, the chain goes to `test_run` with no implementation session.
     - Passing: the task is `done` with no commit, and `task_already_satisfied` is emitted with `planned: true`.
     - Failing: the plan goes back to the planner, in a new planning cycle, with the failure as a `test-run` finding.
   - Only the planner's handoff record exists for the task, since there is no implementer session.
2. **Stage 4 allows two rewrites.** The new key `limits.test_rewrites` is optional, with a default of 2, so the third rejection escalates. This is one more writer round and one more review: about 0.015 USD in run 9's prices. A test that pins the old limit sets it to 1.
3. **Two more hygiene guard rules** (decision 0080's list): `outside-plan` and `dynamic-path`.
   - The block still stops the write, is a `guard_blocked` event, and the model sees the guard's message.
   - A file that still changed outside the session's files is caught by the after-session checks as before: `out_of_plan` and `write_violation` stop with `STUCK-POLICY`, and stage 4 checks that only test files changed.
   - Still escalating: `outside-workspace`, `tests-locked`, every package, network, and secrets rule, the git internals, and commands the guard cannot parse.
   - The implementer, test writer, and fix prompts now say: name every write target literally, use no loops over files, and make no scratch or backup copies.
4. **Diagnosis evidence the container can read.** `run_diagnosis` copies the story's logs and the task's `rpi_dir` into `<bundle stem>.files/` next to the bundle. The bundle's `read_only` names them relative to the bundle's folder. `BuilderContainerExecutor.prepare` stages that folder inside `/bundle`, so the same paths resolve in the container (`/bundle/<task>.diagnosis-<n>.files/logs`) and in-process.
5. **The pack holds run 9's answers** (owner):
   - BR-04: the exact message and the link (#63).
   - BR-05: no home directory means no user cache, no crash, and a warning from `--update` (the product's hand fix `9a49b74`).
   - BR-10/BR-11: without `--platform`, every platform of the platform list; with it, only that platform; an empty keyword matches every name (#111, #112).
   - BR-15/BR-17: the resolved primary platform; `common` counts (#80).
   - `06-technical-design.md`:
     - `Config` reads seven variables (#61);
     - `LocalCache.root` is an `Option`, and there is `has_dir`;
     - `fetch_page` returns `Result<Option<Vec<u8>>>` (#61), with a connect timeout on the client and a per-request timeout (#62);
     - `render_page(..., out: &mut impl Write)` (#70), with its line rules (#72) and the `plain` and ANSI-strip split (#73);
     - `parse_color_env` returns the local `Style` (#77).
   - **AC-057** (BR-27, BR-08: the bundle URL from `TLDR_DOWNLOAD_CACHE_LOCATION`), on T19 (TLDR-31).
   - **AC-058** (BR-10, BR-11: pages only under `common`), on T21 (TLDR-34).
   - Each new AC has a test-plan row.
   - T4's checklist no longer says `NON_ALPHANUMERIC`; it now matches decision 0114.
   - No AC is added for the no-home case: a `cargo test` cannot set up a user with no home directory, so the AC could only escalate.

## Not changed

- Questions still escalate. A real decision is still the owner's.
- The test-run ladder, the critic's revise cap, and the fix-round limit are unchanged.
- Run 9's saved files are not replayed with the new rules. Run 10 starts fresh on the changed pack.
