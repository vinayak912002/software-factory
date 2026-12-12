# Build progress

| Epic | Status | Tasks done |
|---|---|---|
| E0 | Done | 13 of 13 |
| E1 | Done | 16 of 16 |
| E2 | Done | 13 of 13 |
| E3 | Done | 13 of 13 |
| E4 | In progress | 9 of 13 |
| E5 | Not started | 0 of 9 |
| E6 | Not started | 0 of 12 |

Next task: E4-S4-T2

---

## 2026-12-06 · Plan change · Design phase before the build (0145) · Plan change

- **Owner's direction:** the factory works in two parts. Phase A turns the pack into a middle layer (code knowledge graph, use cases, data model, architecture, design decisions); once people approve the whole layer, Phase B builds from it with the RPI cycle. The target picture is `factory-flow.html` in the repository root (not committed, owner's choice).
- **Owner's choices:** the code knowledge graph is model-written (code checks verify its files and symbols); the other artifacts are agent-written, checked by code, and reviewed by a reviewer session; then one owner approval covers the layer; JSON is the source of truth, Mermaid is rendered from it.
- **Owner: "the phase 2 should take the phase 1 output as its input".** So Phase B reads only the approved, frozen design snapshot (containers mount `/design`, not `/pack`); the pack text it needs is carried verbatim by a code-built requirements catalogue; the work plan (epics, stories, tasks) is written in Phase A, and the Jira recording becomes an optional seed (Q13 answered). Hidden scenarios stay verifier-only.
- **Plan change:** new epic **E6** with 12 tasks (E6-S1-T1 to E6-S5-T1), two new rows in the coverage table, Q13 answered, **Q14** open (E6 before or after E5?). Decision: `docs/decisions/0145-design-phase-before-build.md`.
- **No code changed.** E4-S4-T2 (run 10) is unaffected; the next task is unchanged.

## 2026-12-02 · E4-S4-T2 · Fewer noise escalations (0143), run 9's answers in the pack, hand-off kit (0144) · In progress

- **Session start:** the repository matched the log (clean, `fc49fb4`).
- **The owner's goal, restated:** the factory should run smoothly and deliver a finished product with minimal escalations; eliminating escalations is not the goal. Run 9's named escalations were sorted into real decisions and pack gaps on one side, and noise on the other.
- **Decision 0143 (owner chose the five fixes; the mechanics are Claude's, flag if wrong):**
  1. A planner can return `already_satisfied: true` when the baseline passed (#77, #78). The critic checks it, then the chain goes straight to `test_run`, and the task is done with no implementer and no commit.
  2. `limits.test_rewrites`, default 2: stage 4 allows two rewrites (#67, #71, #76).
  3. `outside-plan` and `dynamic-path` guard blocks are hygiene: logged, not escalated (#59, #75). The after-session diff checks still stop real writes. The prompts now say: literal paths, no loops, no scratch copies.
  4. Diagnosis evidence is copied next to its bundle and staged inside `/bundle`, with relative paths (#111's empty diagnosis).
  5. Pack:
     - BR-04, BR-05 (no home), BR-10, BR-11, BR-15, and BR-17 were clarified, and `06-technical-design.md` now matches run 9's answers;
     - **AC-057** (BR-27) is on TLDR-31, and **AC-058** (`common`-only list and search) is on TLDR-34;
     - recording regenerated (decision 0022 addendum); `factory check` → `READY`; `validate_pack.py` → `READY`.
- **Decision 0144, the hand-off kit (owner's request):**
  - `docs/setup.md`, `scripts/doctor.py`, `scripts/make_env.py`, `scripts/make_handoff_zip.py`, and `factory.tldr.yaml.example`;
  - an optional `postgres` Compose service (profile `localdb`);
  - the hook falls back to uv;
  - the `CLAUDE.md`, README, and hook notes send a tester to `docs/setup.md`.
- **Checks:** unit + fault suites: 2166 passed, 2 skipped. `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean. The doctor on this machine: 0 FAIL.
- **Images:** `factory-builder`, `factory-verifier`, and `factory-builder-rust` were rebuilt with the 0143 code. Image tests: 18 passed. The doctor here: 22 OK, 0 WARN, 0 FAIL.
- **Hand-off zip, checked from a fresh unzip** (463 files, 1.8 MB):
  - it holds no `.env`, `factory.yaml`, run data, or `.git`, and no value of the local `.env`;
  - `uv sync` → `make_env.py` (it refuses a second run) → `factory.yaml` from the template (dry run, local `app_repo`) → doctor with 0 FAIL (WARN only for the empty API key);
  - the scripted full smoke build passed, and the unit + fault suites gave 2166 passed, 2 skipped;
  - the `localdb` init script, tried on a spare port, created the three users and databases, and migrations reached `0008 (head)`.
  - Compose was not started from the copy: it shares the project name `software-factory` and would replace the owner's services.
- **Not tried:** a full tldr run in dry-run mode with a local `app_repo` (the owner's runs were live), and a machine other than this one.
- **Next:** **run 10, fresh, tomorrow** (owner). Build the zip to hand on with `uv run python scripts/make_handoff_zip.py`.

## 2026-12-01 · E4-S4-T2 · Stage-6 answers (0142) logged late; images rebuilt; run 9 resumed · In progress

- **Session start:** the repository did not match the log. `9fbc2bd` ("stage 6 reads its sessions' questions and takes owner answers (0142)") had no entry. It was reported to the owner, who said to go ahead.
- **Decision 0142** (recorded in its own file): after each review and fix session, stage 6 reads the story's questions. `answer_code_review` takes the owner's answers, and `Answer: dismiss: R1-F1 …` writes the next review round with that finding dismissed.
- **Checks on `9fbc2bd`:** unit + fault suites: 2150 passed, 2 skipped (the opt-in real-agent tests). `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean.
- **Images:** `factory-builder`, `factory-verifier`, and `factory-builder-rust` were rebuilt from `9fbc2bd`. `kill` is present.
- **#81** was already answered (`dismiss: R1-F1 …`) and closed before this session.
- **Run 9 state when resumed:**
  - Nine of ten stories are `done`: TLDR-2, 6, 9, 11, 14, 18, 21, 25, 28. TLDR-11 got through #81.
  - All 20 tasks are `done`.
  - 279 sessions, about 2.97 USD.
  - An unlogged session had carried the run on after `9fbc2bd`.
- **Resumed** with `FACTORY_FT01_RUN_ID=e8c06681-bb43-4ffa-8f7c-947cf9b32685`.
- **Run 9 reached the release gate** (stage 8). The release issue is #114, open, with no answer yet.
  - TLDR-32 merged after two fix rounds.
  - Stage 7, first pass: 11 of 12 hidden scenarios passed. **HS-06** failed: `--search ""` gave no names for pages cached under `common`.
    - Cause: `cached_command_names` listed only the primary platform (`platforms[..1]`).
    - This is a pack gap: BR-10 says "for the current platform".
  - **First real rebuild round, TLDR-32-R1 (AC-012):**
    - #111 (`STUCK-POLICY`, `rebuild_test_passes`): the new tests seeded only `linux/`, so they passed on the baseline. The owner answered `reopen-tests:` asking for `common`-only tests.
    - #112 (`STUCK-CONFLICT`, the reviewer's question): that answer clashed with AC-011's `--platform linux` exact-set test. The owner answered (c): without `--platform`, every platform in `platform_list()`; with `--platform X`, only `X` (as upstream).
    - Then the tests were relocked, R1's RPI chain ran, and the code review was clean.
    - Stage 7, second pass: **12 of 12 hidden scenarios passed.**
  - **Evidence:** every verdict holds except `requirements_passing`. Its only failing row is **BR-27 `no AC`**, an open owner item. All 75 ACs pass, and there are 0 open escalations (41 resolved).
  - The summary digest (0141) worked on its first try.
  - 298 sessions, 3.13 USD in total.
  - The FT-01 test **failed at `assert all(verdicts.values())`**, on BR-27 alone. Its strict part would fail anyway: pack defects were answered during the run (by design, decision 0096).
- **Factory gap seen again:** the diagnosis bundle gives Windows paths (#111's diagnosis read nothing).
- **Pack fixes to propose (owner):**
  - BR-10/11: `--list`/`--search` cover `platform_list()` without `--platform`, and only `X` with it.
  - BR-27 needs an AC.
  - The earlier pack observations still stand.
- **Release gate: `go`.** The owner chose it, and Claude posted it on #114, then closed the issue. The harness was rerun with the same run ID (1.3 min, no new spend).
  - `release/release-1.json` gives `go`, with commit `30ebb01`.
  - The decision record `adcc149` is committed on the app clone's `main`, after the evidence commit `5daea77`.
  - The run now stands at `close`/`running`. Nothing is built past stage 8 yet.
  - The rerun's test fails at its first assert (`evidence_gate`/`stopped`). That is expected: FT-01 only checks that the run reaches the gate.
- **Product check (owner's request):**
  - The release build ran in `factory-builder-rust`: `--version`, a real `tar` page, no-match search, and a missing page all behave as specified.
  - `cargo test --all-targets` with `--network none`: 110 passed, 0 failed.
  - A README "Testing" section was committed in the app clone (`1eee924`).
  - **With the owner's OK, `main` was pushed to `factory-test`:** `30ebb01..1eee924`, which carries the evidence commit `5daea77`, the decision commit `adcc149`, and the README.
- **Deep test of the product (owner's request), on a fresh clone of `factory-test` at `1eee924`:**
  - `fmt` and `clippy -D warnings` are clean.
  - 110 of 110 tests pass, and four runs had no flaky test.
  - The release build has 0 warnings.
  - Black-box: all 56 ACs, plus edge cases and real-network checks, pass (a stand-in server and the real tldr pages). The 6 first-pass failures were the harness's own mistakes.
  - **One defect:** with no `HOME`, no `XDG_CACHE_HOME`, and a uid without a passwd entry, `tldr <page>` panics at `src/cache.rs:35` (`expect`), exit 101. BR-36 says a cache problem must not stop the page; with `TLDR_CACHE_ENABLED=0` it works. BR-05 does not say what to do when there is no home.
  - Spec-conformant but worth knowing:
    - Platform comes before language (BR-19). So `TLDR_LANGUAGE=de tldr ls` on linux shows English `linux/ls`, not German `common/ls`.
    - An uncached lookup asks every platform (for BR-17's note).
- **The no-home panic was fixed by hand, at the owner's request (not through the factory).**
  - `factory-test` `9a49b74`, pushed to `main`; the app clone was fast-forwarded.
  - `LocalCache.root` is now an `Option`: with no home, nothing is read, stored, listed, or cleared, and the page is still shown. `--update` warns that it stores nothing.
  - `page_path` returns an `Option`, so four test calls changed.
  - `fmt` and `clippy` are clean, 110 tests pass, all 93 black-box checks pass, and `--user 4242` with an empty environment works.
  - The pack should still state the no-home case (BR-05/36) so that a rebuild keeps the fix.
- **Next:** E4-S4-T2's remaining items. Propose the pack fixes (BR-10/11, BR-27) and the factory gaps listed above to the owner.

## 2026-12-01 · E4-S4-T2 · Run 9 stopped at TLDR-11's stage 6 (#81): stage 6 cannot take an owner answer · In progress

- **Session start:** the repository matched the log (clean, `8de19c3`).
- **Run 9 (`e8c06681-bb43-4ffa-8f7c-947cf9b32685`):**
  - The first try (`c631e69d-…`) failed at stage 3: `factory-test`'s `main` still held run 8's build, including its plan commit (decision 0116).
  - **The owner chose to reset `factory-test`:**
    - `main` was tagged `run8-final` (`8762960`), then force-pushed to `29bf112`;
    - run 8's ten story branches were deleted; issues and PRs are kept.
  - **Merged:** TLDR-2, TLDR-6, TLDR-9, TLDR-18. TLDR-21's tests are approved; TLDR-22 and TLDR-23 are already satisfied (#77, #78). TLDR-11 is in code review.
  - **Escalations #59–#80:** all answered by the owner through Claude, who checked each one first.
    - #59 and #75: harmless guard blocks (a scratch `lib.rs.new`; a `for f … "$f"` loop).
    - #61, #63, #72, #80: pack gaps. `fetch_page` returns `Option` (#61). The contribute link is `https://github.com/tldr-pages/tldr` (#63). The renderer drops `#`/`>`/`-` plus one space and writes other lines as they are (#72). BR-15/17 (#80).
    - #62: reqwest 0.12.28 has no blocking `read_timeout`, so a per-request `.timeout`.
    - #64: `ctrlc` approved again (0096).
    - #66: `openssl` blocked; no real-TLS tests.
    - #67, #71, #76: stage-4 rewrite limits; small, valid findings.
    - #68: TLDR-10's plan passed; the reqwest calls were checked in the vendor set.
    - #70: `render_page(..., out: &mut impl Write)`.
    - #73: render, then strip the ANSI codes in `cli.rs`.
  - **Decision 0135 works:** #70 (a stage-4 question) escalated, and its answer reached TLDR-19's bundles.
  - **#75 waited about 9 h.** The owner's choice was made, but Claude's post was interrupted.
  - **#81** (`52ce29b1-…`, `STUCK-RETRY-LIMIT`, TLDR-11, stage 6):
    - The code reviewer's only important finding, R1-F1 ("`--platform` is not checked against `VALID_PLATFORMS`"), is false: clap's `PossibleValuesParser` already restricts it.
    - The three fix sessions each said so through `raise_question`, but stage 6 drops questions. So the round escalated with "no usable fix".
    - **Stage 6 has no answer path:** a saved escalated fix round is reused, and the harness treats the escalation as a stage-4 one.
    - **The owner chose to stop run 9 and fix stage 6** (decision 0142), then resume run 9 with "R1-F1 is wrong; dismiss it".
  - 105 sessions, about 1.1 USD. The process was stopped while waiting on #81, with no session running.
- **Factory gaps seen (not fixed yet):**
  - The diagnosis bundle gives Windows paths, which do not resolve in the container.
  - The planner escalates when a task needs no change (#77, #78). It could take decision 0115's already-satisfied path.
  - The critic had five context stops on TLDR-8.
- **Pack observations:**
  - BR-04 gives no contribute link.
  - The renderer's line rules are not stated.
  - `06` `parse_color_env` types differ from the code.
  - TLDR-7's checklist still says `NON_ALPHANUMERIC`.
  - BR-15/BR-17 are ambiguous.

## 2026-11-30 · E4-S4-T2 · Items 6–8: summary digest (0141), images rebuilt, holdout coverage ×3 · In progress

- **Commit:** "E4-S4-T2 follow-up: the release summary reads a digest of the facts (0141)" (`9a6e266`).
- **Session start:** the repository matched the log (clean, `30329cd`).
- **Item 6 (decision 0141; what the digest keeps is Claude's, flag if wrong):**
  - The summary session now reads `summary_facts(facts)`, not the whole facts. It keeps every verdict and everything that is not passing, and only counts what passes. There are no commit lists, file hashes, or paths, and escalation text is cut to 300 characters.
  - The evidence pack and its `facts_hash` are unchanged.
  - On run 8's facts the bundle goes from 148 575 to 31 352 bytes (3 166 to 760 lines). In run 8 it overflowed the context on all three tries.
- **Item 7:** `factory-builder`, `factory-verifier`, and `factory-builder-rust` were rebuilt from `9a6e266`.
  - The vendored `ipnet` is still 2.12.2, and `kill` is present.
  - Image tests (builder, container session, verifier): 18 passed.
- **Item 8:** `factory check --holdout-coverage` ran three times. Each call gave `READY`, with all 12 scenarios covered and none `partial` (0.0047 USD in total). Only the cited ACs varied (HS-04, HS-06). The checklist warnings are the known keyword hints.
- **Checks:** unit + fault suites: 2140 passed, 2 skipped (the opt-in real-agent tests). `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean; no CR LF in the diff.
- **Notes for the next session:**
  - **Next: item 9, run 9, fresh.** **Do not start it until the owner says so.**
    - Command: `FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s`.
    - Before it: `staging-net` exists, `llm-proxy` is healthy, and Langfuse is up if traces are wanted.
  - Run 9 is the first real use of the rebuild path (`answer_rebuild`, `rebuild_update`) and of the summary digest.
  - Still open: a killed stage-4 writer leaves uncommitted edits; the smoke stages 0–5 failure; the `test_e2e_smoke.py:1241` mypy error; BR-27 has no AC (owner); delete `D:\docker-backup\docker_data.vhdx` after run 9.
  - Never rebuild the images while a factory process is running.

## 2026-11-30 · E4-S2-T5 · Rebuild fix task, second PR, and re-verifying (0137) · Done

- **Commit:** "E4-S2-T5: a rebuild round's fix task merges through its own PR (0137)".
- **Session start:** the repository matched the log (clean, `59ac5e7`).
- **Built** (mechanics in decision 0137's second addendum, flag if wrong):
  - A new rebuild round adds its fix task `<story>-R<n>` to `plan.json`'s new `rebuild` list (`jira.importer.add_rebuild_task`), with a `pending` row. It has no Jira issue, and the recording, its hash, and `plan/plan.md` are untouched. `rebuild_update` joins it to the story and drops the first PR's review and link.
  - The fix task's bundles carry `rebuild: {round, acs}`. A session that changes no plan file is a failed try. A baseline where every test passes stops `STUCK-POLICY` (`limit: rebuild_test_passes`).
  - Stages 4 to 6 and the harnesses' stage 5 work on the round's `-r<n>` branch while its PR is not merged (`rebuild.current_round`, `story_worktree`). The second PR is `github/prs/<story>-r<n>.json`. The merge gate and traceability use `RunPlan.full_plan()`, and evidence uses each story's newest PR and lists the rounds.
  - Supporting changes: session names accept `-R<n>`; the Jira tracker skips the fix task's events; `PlanApprovalGate` finds a task row added after it was made.
  - FT-01 input-pack harness: `reopen=True` plus `rebuild_update`; a rebuild escalation is answered, then the run resumes at `staging`.
  - User manual §8.4a and the file layout; `CLAUDE.md`.
- **Done-when checks:**
  - `uv run pytest tests/fault_injection/test_hidden_scenarios.py` → 4 passed.
    - With BR-02's check removed on `main`, HS-02 fails, and the story is rebuilt once: stage-4 writer and reviewer, then the `SMOKE-2-R1` chain (its baseline failed), then a second code review. It is merged through `SMOKE-2-r1`, and HS-02 passes on the new `main`.
    - The comment-only fix passes its tests, fails HS-02 again, and escalates `rebuild_rounds` once. No round 2 is planned.
  - The full unit and fault suites: see Checks.
- **Checks:** unit + fault suites: 2139 passed, 2 skipped (the opt-in real-agent tests). `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean. Strict mypy on the changed test files reports only the old `test_e2e_smoke.py` error. Smoke integration files `test_smoke_full_build.py` + `test_e2e_smoke.py`: 16 passed, 2 skipped, and 1 failed, the old `test_smoke_run_completes_stages_0_to_5` (`KeyError` on the SMOKE-3 researcher's record).
- **Notes for the next session:**
  - **Next: E4-S4-T2,** items 6–9 of the agreed order: trim the release summarizer's bundle; rebuild the images (`src/` changed); `factory check --holdout-coverage` three times; run 9, fresh.
  - **Do not start run 9 until the owner says so.**
  - The FT-01 input-pack harness's rebuild path (`answer_rebuild`, `rebuild_update`) has not run with real agents yet; run 9 is its first use.
  - Still open: a killed stage-4 writer leaves uncommitted edits; the smoke stages 0–5 failure; the `test_e2e_smoke.py:1241` mypy error (was line 1237); BR-27 has no AC (owner); delete `D:\docker-backup\docker_data.vhdx` after run 9.
  - Never rebuild the images while a factory process is running.


## 2026-11-30 · E4-S4-T2 · FT-01's final check reads ACs, not the "no AC" BR rows (0140) · In progress

- **Commit:** "E4-S4-T2 follow-up: FT-01's final check reads ACs only (0140)".
- **Session start:** the repository matched the log (clean, `fb8037c`).
- **Built** (item 4 of the agreed order; Claude's fix, flag if wrong): the harness's `ac_results(rows)` splits the evidence pack's traceability rows into `{AC: result}` and the BRs that no AC names. The final check runs on the ACs, and the BRs are printed. The evidence table is unchanged.
- **Found:** in the current pack, only **BR-27** (the zip bundle base URL, `TLDR_DOWNLOAD_CACHE_LOCATION`) has no AC. Whether to add one is a pack change, so it is the owner's call.
- **Checks:** `test_ft01_input_checks.py` (2) and `test_stage7_escalation.py` (2) → 4 passed. `ruff check` and `ruff format` on the two harness files are clean. Strict mypy on them reports only the `test_e2e_smoke.py:1237` error that was already there. Only test files changed (no `src/`), so the full suites were not rerun; they passed at `fb8037c` (2122 passed).
- **Notes for the next session:**
  - **Next: E4-S2-T5,** with the E4-S2-T4 entry's notes below. Then items 6–9 of the agreed order: trim the release summarizer's bundle; rebuild the images; `factory check --holdout-coverage` three times; run 9, fresh.
  - **Do not start run 9 until the owner says so.**
  - Still open: a killed stage-4 writer leaves uncommitted edits; the smoke stages 0–5 failure; the `test_e2e_smoke.py:1237` mypy error; BR-27 has no AC (owner); delete `D:\docker-backup\docker_data.vhdx` after run 9.
  - Never rebuild the images while a factory process is running.

## 2026-11-30 · E4-S4-T2 · The FT-01 harness escalates stage-7 stops instead of ending (0139) · In progress

- **Commit:** "E4-S4-T2 follow-up: the FT-01 harness escalates stage-7 stops (0139)".
- **Session start: the repository did not match the log.**
  - `HEAD` was `93cb013` (E4-S2-T4, logged as done), but uncommitted changes reversed about half of that commit:
    - `release/rebuild.py` and `test_rebuild.py` were deleted;
    - the changes to `CLAUDE.md`, the user manual, `test_writer.py`, `graph/{builder,nodes,story_order,worktree}.py`, `test_reopen_tests.py`, and `test_verifier.py` were undone.
  - `verifier.py` still imported the deleted module, so the code could not load.
  - Claude stopped and reported it (§13.3 step 2). The owner chose to keep E4-S2-T4: the diff was saved outside the repository, then `git checkout -- .`.
  - At `HEAD`: unit + fault suites 2116 passed, 2 skipped; `ruff`, `ruff format --check`, and strict `mypy src/` are clean. Where the partial revert came from is not known.
- **Built** (item 3 of the agreed order; mechanics in decision 0139, flag if wrong):
  - In the harness, a failed staging deploy or health check, a holdout writer that is `failed` or `stopped`, or an unavailable scenario run raises `Stage7Error`. Any other exception still ends the process.
  - The harness then opens a run-level escalation (row with no story or task, issue story `STAGE-7`, ID `stage7_escalation_id(run, n)`, open one reused after a restart). It waits for `Answer: <text>`, records it (row resolved, one `decisions` row, no decision file), and runs stage 7 again.
  - `verifier.retry_holdout_writer` sets a failed writer result aside (`writer/retry-<k>.json`). Tries are counted only after it, session numbers go on (cost rows stay unique), and the answer reaches the next bundle's `revision.problems`.
  - User manual §7.2 (FT-01 bullet); `CLAUDE.md`.
- **Checks:**
  - `test_holdout_writer.py` → 76 passed (+4). `tests/fault_injection/test_stage7_escalation.py` → 2 passed.
  - Unit + fault suites: 2122 passed, 2 skipped (the opt-in real-agent tests). `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean. Integration tests were not run.
  - Strict mypy on the harness and the new test (`MYPYPATH="tests/integration;tests/fault_injection"`) reports one error, in `test_e2e_smoke.py:1237` (a `StoryState` dict entry). That file was not changed, so the error was already there.
  - The real-agent harness itself was not run (no run 9 until the owner says so).
- **Notes for the next session:**
  - **Next: item 4 of the agreed order,** the traceability row with no AC (FT-01's final assertion). Then E4-S2-T5 (the "Next task" line), with the E4-S2-T4 entry's notes below.
  - **Do not start run 9 until the owner says so.**
  - The saved partial-revert diff is in the session's scratchpad (`uncommitted-before-restore.patch`), not in the repository. If the owner meant to drop part of E4-S2-T4, it needs its own decision.
  - Still open: a killed stage-4 writer leaves uncommitted edits; the smoke stages 0–5 failure; the `test_e2e_smoke.py:1237` mypy error; delete `D:\docker-backup\docker_data.vhdx` after run 9.
  - Never rebuild the images while a factory process is running.

## 2026-11-30 · E4-S2-T4 · Rebuild rounds from failed scenarios: categories, guard, tests reopened (0137) · Done

- **Commit:** "E4-S2-T4: failed hidden scenarios plan one rebuild round per story (0137)".
- **Session start:** the repository matched the log (clean, `d271379`).
- **Built** (mechanics in decision 0137's addendum, flag if wrong):
  - `factory.release.rebuild`: `failure_category`, `plan_rebuild` (round files `runs/<run>/rebuild/<story>/round-<n>.json`, `factory-rebuild/1`; repeat-safe), the guard (`REBUILD_ROUNDS` = 1, then one story-level `STUCK-RETRY-LIMIT` with `limit: rebuild_rounds`), `rebuild_update` (the staging stage's update), and `answer_rebuild_escalation` (decision committed on `main` in the app clone, story back to `done`).
  - `escalation.reopen.factory_reopen`: `escalation_id: null`, `answer: null`, author `factory`, one finding per failed AC (ID and category only). It is not an `owner_answers` entry.
  - `verify_hidden_scenarios(reopen=True)` plans the rounds (`ScenarioReport.rebuild`).
  - The router goes from `staging` to `tests` for rebuilt stories. A no-go reopen still goes to `build`.
  - Stage 4 puts a rebuilt story's tests on a new `story/<id>-<slug>-r<n>` branch from `main`. This was moved forward from E4-S2-T5, because stage 4 commits the tests.
  - User manual: section 8.4a (rebuild rounds), the rebuild answer in 9.4, section 13, and the file layout.
- **Done-when checks:**
  - `uv run pytest tests/unit/test_rebuild.py tests/unit/test_review_tests_node.py` passes.
  - A failed report writes `round-1.json` and `reopen-<n>.json`, and their findings hold no HS ID, scenario word, or expected/actual value (`test_a_failed_report_plans_one_round_and_reopens_the_locked_tests`).
  - Stage 4 rewrites, reviews, and re-locks on the `-r1` branch (`test_reopen_tests.py::test_a_rebuild_round_rewrites_reviews_and_relocks_on_a_new_branch`). The stage-4 test lives there, next to the locked-story fixtures, because importing them into `test_review_tests_node.py` would be circular.
  - A second failing report escalates once and plans no round 2. The same report twice changes nothing.
- **Checks:** unit + fault suites: 2113 passed, 2 skipped (opt-in real-agent tests), 3 failed. All 3 failures were routing tests in `test_graph_state.py` that expected `staging` → `build`. They were updated to the new rule, and `test_graph_state.py` + `test_rebuild.py` → 124 passed. `ruff check`, `ruff format --check`, and strict `mypy src/` are clean. Integration tests were not run.
- **Notes for the next session:**
  - **Agreed order (2026-11-30) goes on with item 3:** the FT-01 harness escalates instead of crashing on staging and holdout failures. Then item 4 (the traceability row with no AC), then E4-S2-T5. "Next task" names E4-S2-T5 as the next plan task; items 3 and 4 come first.
  - For E4-S2-T5:
    - The FT-01 input-pack harness still passes `reopen=False`. Switch it to `reopen=True` + `rebuild_update` once the fix task exists.
    - A later no-go reopen of a story that already had a round would reuse its `-r<n>` branch (`_StorySetup.rebuild_round`). Handle it.
    - The fix task's key is `RebuildRound.task_key`, and its bundle data is `RebuildRound.for_builders()`.
  - **Do not start run 9 until the owner says so.**
  - Still open: a killed stage-4 writer leaves uncommitted edits; the smoke stages 0–5 failure; delete `D:\docker-backup\docker_data.vhdx` after run 9.
  - Never rebuild the images while a factory process is running.


## 2026-11-30 · E4-S4-T2 · Holdout coverage on the real proxy; stage-4 questions and answers (0135) · In progress

- **Commits:** `a9eda84` (0134 addendum), then the "stage 4 reads its sessions' questions" commit (0135).
- **Session start:** the repository matched the log. The owner started `llm-proxy` only (Langfuse off).
- **Holdout coverage, first real run (0134 addendum):**
  - The first call failed with HTTP 400 (`temperature: 0`, which Haiku 5.5 refuses). `temperature` is no longer sent.
  - On the current pack, 11 of 12 scenarios are covered, including all five of run 8's gaps (0.0015 USD).
  - **HS-05 is missing:** the pack does not say what happens when writing to the user cache fails. **Decision 0136 (owner approved Claude's draft):** the pack now has BR-36, AC-055, and two test-plan rows, and TLDR-26 and TLDR-27 carry them. `factory check` and `validate_pack.py` both → `READY`, and HS-05 is covered. On that call HS-07 came back `partial` (an empty `XDG_DATA_DIRS` entry), though it was `covered` the call before. With no `temperature`, the check's answers vary between calls. Whether HS-07 needs a rule is the owner's call.
- **0135 (owner: fix both before run 9; Claude chose the details):**
  - Stage 4 now checks the story's questions folder after each writer round and reviewer session, the same way the RPI chain does. A question escalates under its own ID and code. The outcome is saved once per session, so a replay stops at the same point.
  - `answer_story_tests` now records through `record_answer`: the decision file is committed in the worktree and a `decisions` row is written. The story's task bundles therefore get the answer. This closes #27/#34/#38/#52 and #40.
- **Checks:** unit + fault suites: 2099 passed, 2 skipped (the opt-in real-agent tests). The 4 new tests are in `test_review_tests_node.py`. `ruff`, `ruff format --check`, and strict `mypy src/` are clean. Integration tests were not run; the old `test_smoke_run_completes_stages_0_to_5` failure is still open.
- **Plan change (decision 0137, owner chose all four points):** failed hidden scenarios rebuild their story.
  - Builders see only AC IDs and a derived category.
  - Tests first: the locked tests are reopened, then one fix task `<story>-R<n>` runs on a new branch from `main`.
  - One automatic round per story; a second failure escalates `STUCK-RETRY-LIMIT` (`rebuild_rounds`).
  - New tasks E4-S2-T4 and E4-S2-T5 (E4: 7 of 13). Next task: E4-S2-T4. E4-S4-T2 (run 9) waits for E4-S2-T5.
- **Notes for the next session:**
  - **Start E4-S2-T4** from decision 0137. Its mechanics are Claude's (flag if wrong).
  - **Do not start run 9 until the owner says so.** It must be fresh, and it comes after E4-S2-T5.
  - **Order agreed with the owner (2026-11-30):**
    1. Done (decision 0138, owner chose "skipped"): BR-07 says an empty or relative `XDG_DATA_DIRS` entry is skipped; AC-056 and test rows added on TLDR-26/TLDR-27. `factory check` and `validate_pack.py` → `READY`; coverage: all 12 scenarios covered (one call).
    2. E4-S2-T4.
    3. The FT-01 harness escalates instead of crashing on staging and holdout failures.
    4. The traceability row with no AC (FT-01's final assertion).
    5. E4-S2-T5.
    6. Trim the release summarizer's bundle.
    7. Rebuild the builder and verifier images, once, after E4-S2-T5.
    8. `factory check --holdout-coverage` three times; any `partial` or `missing` is a lead for the owner.
    9. Run 9, fresh.
  - The 0137 mechanics stay as written (owner kept the fix task's risk from the story's tasks and `STUCK-POLICY` when the reopened tests already pass).
  - `D:\docker-backup\docker_data.vhdx`: delete after run 9 completes (owner).
  - **Also still open:**
    - a killed stage-4 writer leaves uncommitted edits;
    - the smoke stages 0–5 failure;
  - Never rebuild the images while a factory process is running.

## 2026-11-29 · E4-S4-T2 · Run 8 reached the go or no-go gate and ended no-go; fixes 0118–0132 · In progress

- **Commit:** see the "E4-S4-T2 in progress: run 8 fixes 0118–0120" commit and the "E4-S4-T2 in progress: turn limits continue, loops are stuck; kill in the Rust image (0121, 0122)" commit, then the 0123, 0124, 0125, 0125-addendum, 0126, 0127, 0128, 0129, 0130, 0131, and 0132 commits. The owner OK'd each.
- **Session start.** The previous session (2026-11-28) started run 8 and wrote decisions 0118–0120 with their code. It did not log or commit them. This session reported the mismatch (§13.3 step 2), and the owner said to go ahead.
- **Run 8** (`698bb84e-35c9-43fb-8a87-8cb3b65711e7`, fresh on `factory-test` from `29bf112`; status `running`; 54 `costs` rows, 0.51 USD at #29):
  - **TLDR-2 is merged** (PR #20). TLDR-3 and TLDR-4 are done.
  - **Escalations #18, #19, #21–#26** are answered by the owner and resolved; the run continued from each.
  - **#27** (`a0b47441-…`, `STUCK-RETRY-LIMIT`, TLDR-6, stage 4). Review round 3 rejected round 5's tests (weak AC-038/BR-04 checks, three files for other stories' ACs). Round 6 fixed them. Review round 4 rejected round 6 on a pack defect.
  - #27 answered (below). Writer rounds 7 and 8 fixed one review finding each, then #28 (`673cac19-…`, `STUCK-RETRY-LIMIT`) came: `06-technical-design.md:81` gives `fetch_page` the type `anyhow::Result<Vec<u8>>` but also says "404 → `Ok(None)`". The owner chose `Result<Option<Vec<u8>>>` (a pack typo). The answer, posted with the owner's OK, told the writer to add a one-line comment, because a round that changes no test file fails the code check. TLDR-6's tests were then approved and locked.
  - **TLDR-7 is done.**
  - **#29** (`a9f96562-…`, `STUCK-CONFLICT`, TLDR-8, implement): the locked `test_ac_044` spawns an external `kill`, and `factory-builder-rust` had none (Claude checked). The owner chose to install `procps` (decision 0122). Run 8's process was stopped while it waited on #29, all three images were rebuilt, and #29 was answered "re-run with no change".
  - **#30:** the #29 rebuild broke the vendored `ipnet` (0123); answered and fixed. TLDR-8 is done, and **TLDR-6 is merged** (PR #31).
  - **TLDR-9** (stage 4):
    - #32 (`STUCK-POLICY`): the network guard blocked `openssl version`. The owner called it harmless, and the committed round 2 went to review.
    - #34 (`STUCK-RETRY-LIMIT`; the writer's own question `baaed7e6` was dropped by the stage-4 gap): the reviewer wanted real-TLS tests for AC-039/AC-040. The owner accepted plain-HTTP tests as a gap of the offline setup.
    - #35: see 0124. TLDR-9's tests were then approved and locked.
    - #36: TLDR-10's plan approval (high risk). The owner passed it after Claude checked the reqwest calls it needs exist in the vendored crate.
  - **#33** (`STUCK-POLICY`, TLDR-18/TLDR-19): a factory bug, see 0125.
  - **TLDR-10 is done, and TLDR-9 is merged.**
  - **TLDR-18** (stage 4): #38 (`STUCK-RETRY-LIMIT`). The writer's two questions were dropped again by the stage-4 gap: the `:unit` tests cannot capture `render_page`'s stdout. The owner chose a writer argument (`out: &mut impl Write`), which is a pack observation. #39 was the 0125 side effect, see its addendum. TLDR-18's tests were then approved and locked.
  - **TLDR-19:**
    - #40 (`STUCK-CONFLICT`): the researcher could not see the #38 answer, because stage-4 answers do not reach the story's task agents. The owner confirmed writer-first.
    - The critic's third `revise` then reused #39's ID and was resumed with #39's answer. Claude stopped the run (see 0126).
    - #41: the critic's limit, raised again under a new ID. The owner upheld both findings (an AC-026 reset; `parse_color_env` keeps the design's tuple). TLDR-19 is done.
  - **TLDR-20:** #42 (styled only with `-c` or on a terminal; `-m` wins) and #43 (strip the ANSI codes in `cli.rs` when output is not styled). TLDR-20 is done, and **TLDR-18 is merged**.
  - **`cargo fmt --check` failed on `main`** (the owner saw it): see 0127. `main` was repaired and pushed (`c90d1d6`).
  - **TLDR-21** (stage 4): the process was stopped for 0127 and killed writer session 34 mid-run. That session had written the AC-027/028/029 unit tests into `tests/render_unit.rs`, uncommitted. The rerun round saw no change of its own, so it was rejected and #45 came (`STUCK-RETRY-LIMIT`). Repair (owner OK'd): the edits were formatted and committed as `233154e` (`TLDR-21: tests from an interrupted test writer session`), and #45 was answered "keep and review them".
- **Fixes, each with its decision:**
  - **0118:** a decision record's commit starts with its task's or story's key; the traceability check links older keyless records by their `- Story:` line (#21).
  - **0119:** a story starts only once the stories it waits on are merged (#23; TLDR-6's branch was repaired with a merge of `main`, `ca15efa`, and a new lock).
  - **0120:** at stage 4, the owner's answer lets a `STUCK-SAFETY` stop go on (#26).
  - **0121 (owner's rule; the scope is Claude's, flag if wrong):**
    - a session that reaches `max_turns` writes its summary and is continued like a context stop: not a failure, no cap;
    - only a session the SDK's stuck detector flags is stuck: one fresh retry per step, then `STUCK-LIMIT` `limit: loop`;
    - this covers the RPI steps and the stage-4 writer; other roles still count either stop as a try;
    - the owner asked after Claude explained how retries are counted;
    - no session in runs 6–8 ever hit `max_turns`.
  - **0122:** `procps` in `factory-builder-rust` (#29).
  - **0123 (Claude's mistake, fixed):** the #29 rebuild vendored `ipnet` 2.12.3 while the app's lock pins 2.12.2, because `deps/` had no `Cargo.lock` and the build fell back to the newest crates. TLDR-8 could not compile (#30). `deps/Cargo.lock` now pins the vendor set (`ipnet` 2.12.2), and the Dockerfile vendors `--locked` only. #30 was answered "re-run with no change" with the owner's OK.
  - **0124 (owner chose the code fix):** in stage 4, a writer round that answers the owner and keeps the committed tests now goes to a fresh review, not a rejection. A new escalation's ID counts answers set aside under `superseded/`. For #35, TLDR-9's rounds 4 and 5 rightly kept round 2's tests, because Claude's #34 answer asked for an edit round 2 had already made. Repair: #35 answered and recorded; `write-5`/`result-5`/`answer-3` moved to `tests/TLDR-9/superseded/`.
  - **0125 (Claude's fix, owner OK'd; flag if wrong):**
    - an escalated story that has started keeps its place as the active story. Before, TLDR-18 overtook TLDR-9 while TLDR-9 waited on #32, and TLDR-19 started with no tests (#33);
    - the harness's `run_task` invokes a chain that ended `awaiting_approval` again, so an answered plan approval resumes in the same process. #36's `pass` had run nothing;
    - repair: #33 answered and resolved, TLDR-19 `pending`, TLDR-18's empty worktree and branch removed, TLDR-19's diagnosis set aside;
    - addendum: the harness's build skips the active story until its tests are approved or locked (#39).
  - **0126 (Claude's fix; flag if wrong):** a derived escalation ID whose recorded row has a different stop code is skipped, so an answer is never handed to a stop it was not given for. Repair: the overwritten diagnosis was set aside.
  - **0127 (owner OK'd):** a writer round's tests are formatted before every commit, not only when its checks passed. All of a story's changed test files are formatted and committed just before the lock. Repair: four TLDR-18 test files were formatted on `main` and pushed.
  - **0128 (owner OK'd):** the test reviewer's bundle holds only the story's own test files in full, and earlier stories' tests by path. Before, it held every test file in the worktree, which outgrew the context.
  - **0129 (owner chose full suite + fmt):** the merge gate also runs `test_runner.suite_command` (`cargo test --all-targets`) once, and `lint` runs `cargo fmt --check` first, so the gate checks what CI checks. The harness's plan gate knows every task of the run.
    - Repair: `ac_048` fixed on `main` (`6f975fb`, pushed); `main` merged into TLDR-28 (`bbad7a0`); TLDR-28 re-locked.
  - **0130 (owner):** `staging.digest_command` is `git -c safe.directory=/workspace rev-parse HEAD`. The staging build, smoke, and serve steps were dry-run and pass.
  - **0131 (the owner's 0121 rule, applied to the holdout writer):** a holdout session that runs out of room is continued from its files and summary, and is not a try. Repair: the `failed` result was set aside, and sessions 1–3 were marked continued.
  - **0132 (owner):** failed hidden scenarios go to the release gate as evidence (`verify_hidden_scenarios(reopen=False)`); the owner reopens stories there. Repair: TLDR-18, TLDR-25, and TLDR-28 set back to `done`. Follow-up: a rebuild path from failed scenarios (AC IDs only).
- **Pack observations for the owner:** `06-technical-design.md:81` (`Vec<u8>` should be `Option<Vec<u8>>`); `08-test-plan.md:63-65` tags three `build_page_url` tests (BR-26) as `@AC-037:unit`, but AC-037 is the `User-Agent` header. The reviewer raised this as question `dcdf2048-…` (`STUCK-CONFLICT`).
- **Known, not fixed (owner: answer now, fix later):** stage 4 does not read questions raised by the test writer or reviewer. Only the RPI chain imports them. So `dcdf2048` stayed a file under `rpi/TLDR-6/TLDR-6/questions/`, the reviewer's verdict counted as a plain rejection, and the rewrite limit gave #27 a generic question. It happened again for TLDR-9 (`baaed7e6`, #34) and TLDR-18 (#38). A second gap: stage-4 owner answers do not reach the story's RPI bundles, so #40 asked #38's question again. Claude recommends fixing both next.
- **#27's answer (owner's choice, option (b)), posted with the owner's OK:** retag the three URL tests for BR-26, add a `@AC-037:unit` test (`ac_037__unit__` in its name) that checks the `User-Agent` through `PageFetcher` against a local mock server, and keep the rest of round 6.
- **Checks:** before the first commit, unit + fault suites 2052 passed, 2 skipped; after 0121, 2066 passed, 2 skipped; after 0124, 2069 passed, 2 skipped; after 0125, with the two smoke integration files added, 2086 passed, 4 skipped, and 1 failed: `test_e2e_smoke.py::test_smoke_run_completes_stages_0_to_5` (`KeyError` on the SMOKE-3 researcher's record). It already fails at `42941be`, before this session, so it is not from these changes. Earlier sessions ran only the unit and fault suites. It is not fixed; after the 0125 addendum, 2087 passed, 4 skipped, and the same 1 failed; after 0126, 2090 passed, 4 skipped, and the same 1 failed; after 0127, 2093 passed, 4 skipped, and the same 1 failed; after 0128, 2094 passed, 4 skipped, and the same 1 failed; after 0129, 2097 passed, 4 skipped, and the same 1 failed; after 0131, 2100 passed, 4 skipped, and the same 1 failed; after 0132, 2101 passed, 4 skipped, and the same 1 failed; the builder, container-session, and verifier image tests passed (18); `ruff`, `ruff format --check`, and strict `mypy src/` are clean; no CR LF in the changed files.
- **Notes for the next session:**
  - **Do not start run 9 until the owner says so.**
  - **Why the five hidden scenarios failed.** `build-input/` does not describe these behaviours. The holdout caught them, as it should.
    - HS-09: an invalid `TLDR_CACHE_MAX_AGE` falls back to the default.
    - HS-03: a damaged cache entry is fetched again.
    - HS-11: CRLF pages are normalised.
    - HS-01: `--update` skips a missing language bundle.
    - HS-12: unsafe zip entries are skipped. Claude also called TLDR-29's whole-bundle reject "a security improvement" on #54 instead of flagging that it differs from the Python client.
  - **Planned next (owner to approve and order):**
    1. Done (decision 0133): the pack now states the five behaviours (BR-06 edited; BR-32 to BR-35; AC-050 to AC-054, with test-plan rows and Jira tasks). Claude drafted it and the owner approved it. `factory check` and `validate_pack.py` both → `READY`. Run 9 must be fresh, because the plan changed;
    2. a rebuild path from failed scenarios (0132's follow-up: AC IDs only, with a loop guard);
    3. smaller fixes: trim the release summarizer's bundle; the traceability row with no AC; the harness should escalate, not crash, on staging and holdout failures;
    4. then run 9, fresh.
  - **Done (decision 0134, owner chose these two checks):** `factory check` prints the pack checklist's warnings, and `factory check --holdout-coverage` makes one model call listing which spec IDs state each hidden scenario. On the pre-0133 pack, the checklist flags all five of run 8's gaps. **2026-11-30: first real run.** The call first failed with HTTP 400 (`temperature: 0`, which Haiku 5.5 refuses); `temperature` is no longer sent (0134 addendum). On the current pack 11 of 12 scenarios are covered, including all five of run 8's gaps (0.0015 USD). **HS-05 is missing** (partly BR-05): the spec does not say what happens when writing to the user cache fails. A pack change is the owner's.
  - **Also still open:**
    - the stage-4 question gap (#27, #34, #38, #52) and stage-4 answers not reaching the RPI bundles (#40);
    - the older `test_smoke_run_completes_stages_0_to_5` failure;
    - `D:\docker-backup\docker_data.vhdx` (69 GB; ask the owner before deleting it).
  - Resume run 8; do not restart it: `FACTORY_TEST_FT01_INPUT=1 FACTORY_FT01_RUN_ID=698bb84e-35c9-43fb-8a87-8cb3b65711e7 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s`.
  - Resume run 8 from TLDR-21's stage 4. Six stories are left after TLDR-18: TLDR-11, TLDR-14, TLDR-21, TLDR-25, TLDR-28, TLDR-32 (TLDR-21 is active).
  - **TLDR-21 is merged** (after #45). CI run #20, TLDR-21's branch push, failed `cargo fmt --check`: the branch was made before `c90d1d6`, and its PR check and `main` passed.
  - **TLDR-11:** #47 (`STUCK-CONFLICT`): `platform_list(None)` reads `TLDR_PLATFORM`, as the locked tests expect; the warning goes to stderr in yellow. TLDR-12 is done, and TLDR-11 is merged.
  - **TLDR-14** (stage 4): #49 (`STUCK-RETRY-LIMIT`). The reviewer hit the context limit three times, because the review bundle held all 29 test files (see 0128).
  - **TLDR-14, TLDR-25 merged.** #50 (TLDR-16: platform-major lookup, one hit per platform, as the Python client does). #52 (TLDR-25: `LocalCache` honours `use_cache`, a pack observation).
  - **TLDR-28:** #54 (TLDR-29's plan) was passed, and recording the answer crashed the harness (`KeyError: 'TLDR-29'`). CI failed `cargo test` on `main` after TLDR-25 (`ac_048` depended on test order). See 0129.
  - **TLDR-28, TLDR-32 merged: all 10 stories are done** (`main` = `8762960`; 236 sessions, 2.31 USD). TLDR-28 was the first story through the 0129 gate. #55 (TLDR-29): the edit guard blocked `touch src/lib.rs`, which is harmless; the owner said go on.
  - Claude Code stopped run 8's process once for low memory (2.1 GB free); the owner said restart.
  - **Stage 7:** `staging.digest_command` failed in the container (git "dubious ownership"); see 0130. After the fix, staging deployed (deploy 1).
  - **The holdout writer** stopped at the context limit three times, starting over each time; see 0131. The harness ended the process, because it does not escalate.
  - **Hidden scenarios: 7 of 12 pass.** HS-01, HS-03, HS-09, HS-11, and HS-12 find real gaps: a missing language bundle, a damaged cache entry, an invalid max age, CRLF pages, and unsafe zip entries. The reopened stories had no build work, so the run looped; see 0132.
  - **Release gate reached (#58): E4-S4-T2's target (decision 0117) is met.**
    - Every story and task is done.
    - Merge gates, test runs, and traceability are green; staging deployed.
    - Hidden scenarios: 7 of 12. The AI summary is "not available": its 148 KB bundle overflowed the context three times.
    - All 29 escalations were answered by the owner.
  - **The owner answered `no-go`, naming no story:** "5 of 12 hidden scenarios fail …; the factory has no rebuild path from scenario failures yet (decision 0132). Fix that path, then build again."
    - The gate recorded it as outcome `end` (`runs/<run>/release/release-1.json`); the run is `stopped`.
    - The decision record `docs/decisions/2e8cb064-….md` is committed on `main` in the app clone (`0124de6`, not pushed).
  - **Totals:** 243 sessions, 2.43 USD (`costs`). Langfuse was stopped by the owner part-way through, so traces are incomplete.
  - **FT-01's final assertions fail as expected:** not every AC passes, and the traceability table has a row with no AC (`None`).
  - **Owner: no new run today;** run 9 is for the next session.
  - **Known, not fixed:** a killed stage-4 writer session leaves its edits uncommitted in the worktree. Stage 4 has nothing like the implement step's interrupted-session cleanup (decision 0089). Stop a run only between sessions.
  - Pack observations for the owner: `render_page` writer-first (#38/#40), the colour default (#42/#43), plus those listed above.
  - Never rebuild the images while a factory process is running (decision 0121: `ExecutionOutcome` forbids the new `looped` field in an old host process).
  - The stage-4 question gap above still needs a fix with a decision.

---

## 2026-11-28 · E4-S4-T2 · Runs 6 and 7 ended; replay, bundle, no-change, and app-repo fixes · In progress

- **Commit:** see the "E4-S4-T2 in progress: replay, bundle, no-change, and app-repo fixes; plan change 0117" commit. The owner OK'd it.
- **Plan change (owner, decision 0117).** E4-S4-T2's target is now a run that reaches the go or no-go gate, with every escalation answered by a person and the run continuing from it. It is no longer a run with no escalation. The pack's FT-01 is unchanged and stays E5-S1-T2's test.
- **Checks at the start of the session:**
  - the full unit suite passed, 2013 tests, including 0110's last fixes;
  - `factory check` printed `READY`.
- **Run 6** (`b19a1ff6-…`) **is ended.**
  - **TLDR-7 is done.** `implement-2` took the #14 answer (`connect_timeout` + `timeout`), was committed as `bc98e81`, and passed its tests on the first try.
  - **TLDR-8:**
    - #15 (`STUCK-MISSING-INFO`): the planner could not verify the `ctrlc` approval that the checklist cites as decision 0098. The owner answered "approved", and Claude posted it with the owner's OK.
    - #16 (`STUCK-CONFLICT`): a Jira plan defect, fixed by decision 0114. #16 stays open as the record.
  - **Spend** (`costs` rows): 0.12 USD this session, 0.68 USD for run 6 in total, 69 sessions. Two killed sessions were billed by the proxy but are not in `costs`.
- **Fixes, each with its decision:**
  - **0112, replay.** A replayed RPI session stops where it first stopped.
    - Each session's after-session check outcome is saved once as `<step>-<n>.checks.json` and reused.
    - Before, an answered question let the replay pass the stop. The chain committed and tested the old `implement-1`, and `save_record` raised `RecordConflictError`.
    - **Run 6 repair (owner OK'd):**
      - the worktree was reset off the replay's commit, and two folded decision commits were made again;
      - `commit-1`/`tests-attempt-1` were moved to `superseded/`, and `tasks.commit_sha` was set back to `NULL`;
      - saved check files were written for the question sessions.
    - **Claude's first repair was wrong.** It saved a stop for `plan-1`, but the earlier replay had passed it. One stray `research-7` ran before Claude stopped the run.
  - **0113, bundles** (owner chose both trims; the key order is Claude's, flag if wrong):
    - **Test log:** passing sections keep only their headers. Failing sections keep their last 30 lines, plus the cut part's `error`/`-->` lines.
    - **Handoff records:** records with no notes, commit, or tests are left out.
    - **Key order:** every bundle starts with `task`, `previous_session`, then the step's own input (`research_note`, `plan`, …). Reference text and logs come after.
    - **Effect on TLDR-8:**
      - The research bundle went from 108.9 KB to 32.1 KB.
      - Before the trims, research ran into 5 context stops in a row; afterwards it finished in one session.
      - The planner then looped on 4 context stops, because the research note was the bundle's last key. After the reordering, it found #16.
  - **0114, Jira plan (owner's choice).** TLDR-8 gains `src/fetch.rs` and a checklist item: keep `-`, `.`, `_`, and `~` unencoded in `build_page_url`.
    - TLDR-7's `NON_ALPHANUMERIC` encodes `-`, so AC-002 fetched `git%2Dcommit.md`.
    - The pack's `07-source-stack.md:42` wrongly says `NON_ALPHANUMERIC` matches Python's `quote`. This is a pack observation for the owner.
    - The new hashes are in decision 0022. `factory check` → `READY`.
- **Decision 0110 is verified in a real run.** `research-7` stopped at 45 272 of 90 000 tokens and saved a 2 398-character `context_summary`.
- **Machine:**
  - C: filled to 0 GB. Docker's bootstrap then retried `mkfs` on its data disk.
  - Claude stopped Docker and WSL, and backed the disk up to `D:\docker-backup\docker_data.vhdx` (69 GB; ask the owner before deleting it).
  - Claude moved `docker_data.vhdx` to `D:\DockerData\disk\`, behind a junction at the old path. C: now has about 74 GB free, and every image and volume is intact.
- **Run 7** (`c30fa030-…`) **is ended, and it was not a fresh run.**
  - It cloned `factory-test`, whose `main` still held run 6's merged TLDR-2 story.
  - TLDR-2's tests were locked on the first review. TLDR-3 was done in 4 sessions.
  - TLDR-4's tests already passed at the baseline (run 6's code). Three no-change implementer sessions escalated `STUCK-RETRY-LIMIT` (#17).
    - Claude first gave the owner the wrong cause ("TLDR-3's scaffold"). It was corrected in 0115.
  - **0115 (owner's choice):** a no-change session runs the task's tests. Passing means done with no commit (`implement_no_change`, `task_already_satisfied`). #17 was answered with the owner's OK. On resume, TLDR-4 was done after one test run.
  - Stage 6 then reused run 6's merged pull request, because the story branch had the same name. The cleanup raised `PrError: … HEAD 5814f5d… is not merged`.
  - **0116 (owner chose the reset):**
    - A run refuses an app repo with another run's plan commit (stage 3 ends `failed`).
    - Pull request bodies carry `Run: <run-id>`, and only this run's pull request is reused.
    - Claude reset `factory-test`: `main` went from `8f4e29f` to `29bf112`, the empty commit, and the story branch was deleted. Issues were kept.
  - Run 7 spent 0.061 USD (`costs`, 13 sessions).
- **Checks:**
  - unit + fault suites: 2042 passed, 2 skipped, after 0116;
  - `ruff`, `ruff format --check`, and strict `mypy src/` are clean;
  - no CR LF in the changed files.
- **Notes for the next session:**
  - **Start run 8.** This is a fresh run on the empty `factory-test` (`main` = `29bf112`).
    1. Start Docker Desktop (its disk is now on D:), then `docker compose up -d langfuse llm-proxy`. The images are current; no rebuild is needed.
    2. Run `uv run --env-file .env factory check` and confirm it prints `READY`.
    3. Then run, with no `FACTORY_FT01_RUN_ID`: `FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s`
  - **Target (decision 0117).**
    - Bring each escalation to the owner, and post the answer on its issue only with the owner's OK. `gh` is not installed; PyGithub with `GITHUB_TOKEN` posts as the owner.
    - Resume the same run. Do not restart it because it escalated.
    - Expect TLDR-8 to fix TLDR-7's hyphen encoding (decision 0114).
  - **Known, not fixed:**
    - **Agent notes are dropped for nearly every session (owner's call: it is the brief's §7.8 check).**
      - The record check refuses notes that name any file outside `filesChanged`, or any test outside `tests`.
      - Researchers, planners, and critics change no files. So any note naming a file is dropped, and the record is saved `failed`.
      - In run 7, `record_notes_dropped` fired for almost every session, so handoffs carry almost no notes.
    - A rebuilt record does not replace one saved earlier. TLDR-4's `implementer/1` row still has no tests after the 0115 path.
    - A committed implementer's record is checked against the session's own diff, not its commit. TLDR-7's `implementer/2` was saved `failed` because its notes named files only the commit had.
    - The diagnosis bundle lists Windows host paths, which the container cannot open. #15's diagnosis said so.
    - `get_section` on a top-level heading returns a whole document.
    - `perl -pi` is not seen as an in-place edit by the guard.
  - The TLDR-7 checklist line in the Jira plan still says `NON_ALPHANUMERIC`. Changing it is the owner's choice (decision 0114).
  - The planner's research note includes about 12 KB of quoted section text, which repeats `spec` and `design_sections`. It is a candidate trim if the planner hits its context limit again.

## 2026-11-28 · E4-S4-T2 · FT-01 run 6 continued; plan change E5-S6 · In progress

- **Commit:** see the "E4-S4-T2 in progress: FT-01 run 6 fixes, context summaries, plan story E5-S6" commit. The owner OK'd it.
- **Run 6** (`b19a1ff6-…`):
  - **Progress.** TLDR-6's locked tests were reopened (#7), rewritten, fixed by review (unbound mockito mocks), and locked again. TLDR-7 got through research, plan, critique, and into implementation.
  - **Where it stops.** It is waiting on **#14** (`STUCK-CONFLICT`, escalation `2979f0aa-…`). BR-25 asks for a "10-second connection and read timeout", but reqwest 0.12's blocking builder has no `read_timeout`.
    - Claude suggested `connect_timeout(10s)` + `timeout(10s)`.
    - **The owner chose that option.** It was posted on #14 and the issue was closed, so the next resume picks it up.
  - **Spend:** about 0.56 USD of the 5 USD cap.
  - **Issues answered on the owner's behalf, with the owner's OK:** #7 (`reopen-tests:`), #8, #9, #10, #12, #13. All are closed.
- **Fixes, each with its decision:**
  - **0106, guard.** `sed -i -e '<script>'` no longer treats the script as a file. A false `STUCK-POLICY` (#8) came from it.
  - **0107, stage 4.** An answer to a guard-stopped writer whose round still committed tests sends those tests to a fresh review, not a new writer round.
  - **0108, stage 4.** Writer rounds set aside in `tests/<story>/superseded/` keep their numbers, so records and costs never collide. Run 6's stale rounds 5–7 and the #9 answer were moved there.
  - **0109, builder image.** The image installs `ripgrep`.
    - Without it, the SDK's `glob` falls back to Python's recursive glob, which follows folder links.
    - The critic hung at 100% CPU until the 900 s timeout (py-spy stack, run by the owner).
  - **0110, owner's rule.**
    - `limits.context_restarts: null` means no cap. The local `factory.yaml` and the example set it.
    - A context-stopped session writes its own compressed summary. It is one extra model call on a plain-text transcript, with long parts cut to 3 000 characters.
    - The summary goes to the next session as `previous_session.contextSummary`, in RPI steps and in the stage-4 writer.
    - Three fixes were needed before it worked in the container:
      - use the conversation's own agent ("Agent not initialized");
      - no tool history ("thinking block bound to a different conversation");
      - log failures to the session log.
    - **A saved summary has not been seen in a real run yet.** The Rust image with the last fix was ready only at 09:42 UTC.
  - **0111, plan change.** New story E5-S6:
    - T1: `factory run` and a `factory.run.control` core;
    - T2: `factory serve` with a versioned read API at `/api/v1`, OpenAPI, and SSE events;
    - T3: a control API mirrored to GitHub.

    It is dashboard-ready: the database is the only source of truth, and every action goes through one core. E5 now has 9 tasks.
- **FT-01 harness** (`test_ft01_input_pack.py`):
  - A task whose reopen has been re-locked is sent back to `build` once.
  - `run_task` replays past escalations answered earlier, using `resume_task` with the recorded answer.
  - Only a task's newest open escalation is resumed. Older ones are recorded if answered: #13's open row crashed the last process with `ResumeError`.
- **Checks:**
  - full `uv run pytest tests/unit` → **2011 passed**, before 0110's last three fixes;
  - after those fixes, the files they touch: `test_context_limit.py` (48), `test_review_tests_node.py` (27), `test_hooks.py`, `test_reopen_tests.py`;
  - the builder image tests: 11;
  - `ruff`, `ruff format --check`, and strict `mypy src/` are clean, and strict mypy on the harness is clean.
- **Notes for the next session:**
  - #14 is answered. Start Docker, `llm-proxy`, and Langfuse. The images are already current. Then resume:
    `FACTORY_FT01_RUN_ID=b19a1ff6-b34b-40ea-ada9-2beb27f25d01 FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s`
  - At the next `context_limit` stop, check that `critique-<n>.json` (or the step's file) has `result.context_summary`. If it does not, read `context summary` in the newest `logs/sessions/*.log`.
  - **Known, not fixed:**
    - The diagnosis bundle lists Windows host paths for its read-only folders, which the container cannot open.
    - `get_section` on a top-level heading returns a whole document (about 55 000 characters).
    - `perl -pi` (a bundled `-i`) is not seen as an in-place edit by the guard (0106).
  - **Run the full unit suite first.** Its last run after 0110's final fixes was stopped by Claude Code for low system memory, not by a test failure. The owner OK'd the commit without it.

---

## 2026-11-28 · E4-S4-T2 · Reopening a story's locked tests · In progress

- Commit: see the "E4-S4-T2 in progress: reopen a story's locked tests" commit.
- Owner's choices:
  - an owner-triggered `reopen-tests: <what to fix>` answer on a task escalation, which starts a writer round, a fresh review, and a re-lock, then resumes the task at research;
  - the stage-4 compile check is dropped.

  Both are in decision 0105.
- Built:
  - `escalation/reopen.py`: `reopen_story_tests`, `resume_reopened`, `find_reopen`, `relocked`;
  - the answer form in `poll.parse_answer` (verdict `reopen-tests`);
  - the task-escalation issue body names the form;
  - `resume_task(..., at=)`;
  - `run_story_tests` consumes one reopen per approval;
  - reopens in the bundles' `owner_answers`;
  - the FT-01 harness: a reopen goes to `tests`, and `InputPackFactory.run_task` resumes the task after its replay;
  - user manual §9.2–9.4.
- Tests:
  - `tests/unit/test_reopen_tests.py` (5): rewrite, review, and re-lock, then a replay runs no session; the rewrite limit after a reopen; story-level refused; the form; the issue body;
  - `test_escalation_resume.py` +2: the decision, the findings with the log tail, the lock moved aside, no resume before the re-lock, then a resume at research to `done`; no lock refused.
- Checks:
  - **Full `uv run pytest` → 2081 passed, 33 skipped (opt-in), 782 s.**
  - `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean; strict mypy on the harness and the new test is clean too.
  - `factory check` → `READY`.
  - Not run: real FT-01. Docker was not running this session.
- Notes for the next session:
  - Start Docker and pgAdmin, rebuild the three images in order, run `docker compose up -d langfuse llm-proxy`, and check `staging-net`.
  - Resume run 6: `FACTORY_FT01_RUN_ID=b19a1ff6-b34b-40ea-ada9-2beb27f25d01 FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s`.
  - Answer issue #7 with `reopen-tests: tests/lookup_cli.rs binds the mockito Server without mut (E0596 x8); add mut to those bindings and change nothing else.`, then close it.
  - Watch for decision 0104: the replay must reach the same escalation ID `2d023af7-…` for the resume to apply.

## 2026-11-27 · E4-S4-T2 · FT-01 on the input pack · In progress

- Commit: see the "E4-S4-T2 in progress: Rust pack image, one story at a time, FT-01 run fixes" commit.
- Owner's choices (decisions 0092–0103), in brief:
  - Staging and verification:
    - binary download from a served staging container on a new `staging-net`;
    - real tldr pages online;
    - a Rust pack image with crates vendored offline;
    - all tiers on Haiku.
  - Limits:
    - 5 USD per run, enforced by the test harness, since `limits.budget_usd` must stay 150 to match the pack's autonomy policy;
    - `story_minutes` 240.
  - One story at a time as a graph loop.
  - Live GitHub on the public `vinayak912002/factory-test`, from run 4 on. The token now has Contents, Pull requests, Workflows, and Issues read/write.
  - Input defects: the Jira plan fixed for TLDR-5/AC-044, and the pack's other defects answered as owner rather than edited.
  - Stage 4:
    - a stage-4 context restart;
    - orchestrator formatting of tests and code;
    - owner answers to stage-4 escalations.
  - Prompts: bundle-first lookup for the reviewer, researcher, planner, and critic.
- Built (factory):
  - `containers/builder-rust/` with Rust 1.90 and vendored crates (0092).
  - `builder.image` / `git_exclude`, `staging.serve` (`DockerServices`), `verifier.staging_notes`, and an exec `/tmp` in scenario runs (0092).
  - `graph/story_order.py` plus routing after `verify_merge` (0093).
  - Prompt rules: terminal rules, no tool guesses (0094), bundle-first (0103).
  - `test_runner.format_tests` / `format_code` / `format_globs` via `checks/formatting.py`, which restores files the formatter was not given (0094, 0100).
  - `D` deviation IDs (0095).
  - Live PRs push a missing base branch (0096).
  - A stale proxy key alias is replaced (0097).
  - The critic no longer revises for step order alone (0099).
  - Stage-4 context restart (0100).
  - Task rows record their end status (0102).
  - Owner answers to stage-4 escalations: `answer_story_tests`, `owner_answers` (0103).
  - `IssueSpec` takes story-level escalations.
- Built (test-side): `tests/fault_injection/test_ft01_input_pack.py`, the opt-in real FT-01 harness (`FACTORY_TEST_FT01_INPUT=1`):
  - a per-run workspace, and the 5 USD spend cap;
  - the real escalation flow;
  - live or dry-run answer waits for plan approvals, task escalations, and stage-4 escalations, with `*** ANSWER RECEIVED` printed the moment an answer is seen.
- FT-01 runs (85 sessions, 0.71 USD in all; none reached the gate yet):

  | Run | Sessions | USD | Stopped at |
  |---|---|---|---|
  | 1 `7a4bbbad` | 3 | 0.029 | `cd` loop in the writer used the rewrite (0094) |
  | 2 `76984021` | 10 | 0.076 | planner's false fmt conflict (0094) |
  | 3 `a86873e0` | 14 | 0.105 | D-07 not a spec ID (0095) |
  | 4 `659086a5` | 20 | 0.154 | pack's ctrlc gap (answered), then AC-044 before the lookup exists (0098); issue #1 |
  | 5 `86be18e7` | 9 | 0.073 | critic step-order loop (0099); issue #2 |
  | 6 `b19a1ff6` | 29 | 0.273 | **open**: see below |

- Run 6, the current one (workspace `.factory-workspace/ft01/b19a1ff6-…`):
  - TLDR-2 is built, reviewed, and **merged as PR #3**.
  - TLDR-6's tests were approved after the owner's answer on issue #4 (AC-037 tags).
  - TLDR-7 was answered on issue #5 (`fetch_page` → `Result<Option<Vec<u8>>>`) and on issue #6 (retry research). Then it escalated `STUCK-CONFLICT`: **issue #7 is open and unanswered**.
  - That escalation is a real factory gap: the locked `tests/lookup_cli.rs` does not compile (8 × E0596, mockito `Server` bound without `mut`), so TLDR-7's tests can never build.
- Input defects found (for the pack author), all with the factory handling them as designed:
  1. `ctrlc` named in the design but not listed as a dependency (autonomy rule 3);
  2. the Jira plan put AC-044 before the page lookup exists (fixed in the recording, 0098);
  3. `08-test-plan.md` tags `build_page_url` tests `@AC-037:unit`, although AC-037 is the User-Agent rule;
  4. `06-technical-design.md` gives `fetch_page -> Result<Vec<u8>>` but says "404 → `Ok(None)`".
- GitHub: PR #3 is merged. Issues #1, #2 (abandoned runs) and #7 are open; #4–#6 are answered. Actions are red on `main`, all from TLDR-4's unformatted `src/platform.rs` (`cargo fmt --check`). `format_code` stops new cases, and TLDR-8 reformats that file.
- Checks:
  - Unit, smoke, full-build, and fault suites pass after each fix.
  - **Full `uv run pytest` → 2073 passed, 33 skipped (opt-in), 1 failed, 816 s.** The failure was `test_spec_index_pack.py::test_index_has_every_declared_br_and_ac`, whose own ID regex predated decision 0095's `D` prefix. Its regex now takes `D` too: 3 passed.
  - `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean.
  - `factory check` → `READY`.
  - The opt-in builder, session, and verifier container tests pass on the Rust image (17).
- Open findings:
  - **Stage 4 locks tests without compiling them.** A Rust test can't compile before its code exists, so a plain compile check can't tell a test bug from missing code. A locked test with its own bug has no path back to the writer. Next: design "reopen a story's tests on an owner answer" (unlock, writer round with the error as the finding, review, re-lock), plus a compile check that runs at the merge gate or after the story's first task.
  - Decision 0104: a task's escalation ID changes when a resumed chain is replayed after a kill.
  - A stage-4 `raise_question` still counts as an invalid verdict (owner: not now).
  - 0094's "locked tests are formatted" holds only with `format_tests` set.
- Notes for the next session (E4-S4-T2 continues):
  - Rebuild the three images first, in order.
  - Start Docker, `docker compose up -d langfuse llm-proxy`, and check `staging-net` exists.
  - Resume run 6 with `FACTORY_FT01_RUN_ID=b19a1ff6-b34b-40ea-ada9-2beb27f25d01 FACTORY_TEST_FT01_INPUT=1 uv run --env-file .env pytest tests/fault_injection/test_ft01_input_pack.py -s` once the test-reopen path exists; issue #7 is then answered with it.
  - The local `factory.yaml` is now `github.dry_run: false`, `story_minutes: 240`, the tldr `builder`/`staging`/`verifier`/`format_*` keys, and `budget_usd: 150`.
  - High-risk tasks needing plan approval: TLDR-10, TLDR-29.

## 2026-11-27 · E4-S4-T1 · Release issue and go/no-go handling · Done

- Commit: see the "E4-S4-T1 done: go or no-go gate and evidence summary session" commit
- Owner's choices (decision 0091):
  - the summary is a new cheap read-only role, `release_summarizer`;
  - run story keys named in a `no-go` reason reopen those stories, and a no-go that names none ends the run;
  - FT-01 runs on the smoke pack now, and the input pack's FT-01 is a new task. **Plan change:** E4-S4-T2 is added, and E4 now has 11 tasks.
- Built:
  - `release/summary.py`: `SessionSummarizer`.
    - Role `release_summarizer` (cheap). Migration 0008 widens the `session_role` and `cost_role` checks. The role is in all three configs, including the git-ignored local `factory.yaml`.
    - Its only tool is `read_file`, and nothing is editable.
    - Up to `attempts_per_check` tries, then `not available`. A summary that writes the label itself is refused.
    - Run-level cost. Prompt `prompts/release_summarizer.md`.
  - `release/gate.py`:
    - `create_release_gate` opens round `release-<n>`: `runs/<run>/github/releases/release-<n>.json`, plus a `release` escalation row and one notification.
    - `check_release` and `record_release_answer` write the decision row, `docs/decisions/<id>.md` in the app clone, and `runs/<run>/release/release-<n>.json`.
    - `make_evidence_gate_node` routes `go` → `production`, `reopen` → `build`, `end` → `stopped`. With no answer the run is `stopped` and resumes with `Command(goto="evidence_gate")`.
  - `ReleaseSpec` gains `verdicts`, `evidence_hash`, and `story_keys`. `poll.notify_once` is shared with plan approvals. `StageUpdate.reopened` is new.
- Checks:
  - `uv run pytest tests/unit/test_release_gate.py` → 21 passed.
  - `uv run pytest tests/fault_injection/test_ft01.py` → 1 passed, 1 skipped (opt-in). The full smoke stage graph stops at the gate with only `release-1` open: no other escalation, all 4 ACs `pass`, every verdict true. Then `go` → `production` → `close`, and the decision carries the pack's commit and digest.
  - Opt-in real summary session (`FACTORY_TEST_REAL_AGENTS=1 ... -k real_summary`) → 1 passed. One `release_summarizer` session on `claude-haiku-5-5`, 0.0025 USD; the labeled summary was accurate. It ran twice (the second run was only to print the text), about 0.005 USD in total. The builder and verifier images were rebuilt first.
  - `FACTORY_TEST_DATABASE_URL` set: `pytest tests/integration/test_migrations.py` → 7 passed, including a new 0008 test. The dev DB was upgraded to 0008, and `alembic check` reports no new operations.
  - Mutation checks: all 4 caught, each file restored byte for byte. They were:
    - reopen treated as end (3 tests fail);
    - the node rebuilds the pack on every look (5);
    - the summary may write its own label (1);
    - task keys counted as stories (2).
  - **Full `uv run pytest` → 2019 passed, 32 skipped (opt-in), 674 s.**
  - `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean, as is strict mypy on the two new test files.
  - `factory check` → `READY`; the smoke-pack check → `READY`; `validate_pack.py` → `READY`.
- Issues found: none in earlier code.
- Files changed: src/factory/release/{gate,summary}.py, src/factory/agents/prompts/release_summarizer.md, src/factory/db/migrations/versions/0008_release_summarizer_role.py, src/factory/{config.py,db/models.py,agents/container_executor.py,escalation/github_issues.py,escalation/poll.py,graph/nodes.py}, factory.yaml.example, tests/fixtures/smoke-pack/smoke-factory.yaml, tests/unit/test_release_gate.py, tests/fault_injection/test_ft01.py, tests/integration/test_migrations.py, docs/decisions/0091-release-gate-and-summary-session.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Open questions: the "flag if wrong" items in decision 0091.
  - A guard block on the summary is an event, not an escalation.
  - `go` is also written to `decisions`.
  - One round is answered before the next opens.
  - No staging stage node exists, so stage 7 is wired test-side.
  - The real variant makes only the summary session real.
- Notes for the next task (E4-S4-T2, FT-01 on the input pack):
  - First ask the owner for the Rust pack's `staging` section (steps, health checks, image, network) and `verifier.staging_url`, plus the budget and tiers for a real 49-AC build. The proxy still routes every tier to Haiku (decision 0083).
  - There is no `staging` stage node yet: FT-01's `ReleaseFactory.staging` is the template.
  - The release gate needs the scenario label the stage-7 run used (`scenario_label=`) once a run has more than one report.
  - E4-S5-T1 (production) depends only on E4-S4-T1, so it can go first if the owner prefers. Production must use `ReleaseDecision.commit_sha` and `image_digest`.

---

## 2026-11-27 · E4-S3-T1 · Evidence collector and assembler · Done

- Commit: see the "E4-S3-T1 done: evidence pack from tool output" commit
- Owner's choice (decision 0090): the AI-written summary goes through a seam. `build_evidence(..., summarize=)` takes a callable, and the factory adds the label. There is no model call or new role in this task. Stage 8's node (E4-S4) wires a real session; a subtask for that was added to E4-S4-T1.
- Built: `release/evidence.py`
  - `collect_evidence(config, run_id, db_session, *, index=, scenario_label=)`. `config` was added to the plan's signature.
    - Required: the `runs` row, `plan.json`, staging `current.json` plus its record and log, one hidden-scenario report (several → a label is needed), and every story's merged PR file with its gate.
    - A missing one → `EvidenceError.problems`, which names each.
    - Optional: the HS map, older deploys, merge test logs (listed with `found`), and other `reports/` files.
  - Facts:
    - `commit` and `image_digest` (from staging);
    - `verdicts`, `staging`, `hidden_scenarios`, `stories` (gate tests and traceability);
    - the `traceability` table: one row per (BR, AC), with stories, tasks, commits, test files, tests, the result, and hidden scenarios;
    - `decisions`, `escalations`, and `files` (SHA-256).
  - `summarize_evidence`: the label `AI-written summary (not evidence):` is added once. No summarizer or a failure → `not available`; a failure also gives `evidence_summary_failed` with only the error's class.
  - `write_evidence`: `runs/<run>/reports/evidence/{pack.json (summary first), evidence.md, files/}`. The same files go to `evidence/<run-id>/` in the app clone, committed alone on `main` and not pushed.
  - `build_evidence`: the same `facts_hash` → reused, with no summarizer call and no commit.
- Checks:
  - `uv run pytest tests/unit/test_evidence.py` → 17 passed. The story is built and merged by the real stage 4–6 parts with scripted agents; the staging and verifier records are written in their saved formats.
  - Mutation checks: all 4 caught, file restored byte for byte. They were: label dropped (6 tests fail), unmerged PR accepted (1), reuse off (1), failing test not marked `fail` (1).
  - **Full `uv run pytest` → 1997 passed, 30 skipped (opt-in), 679 s.**
  - `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean. Strict mypy on `tests/unit/test_evidence.py` is clean.
  - `factory check` → `READY`, and the smoke-pack check → `READY`.
- Issues found: none.
- Files changed: src/factory/release/evidence.py, tests/unit/test_evidence.py, docs/decisions/0090-evidence-pack.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Open questions: the "flag if wrong" items in decision 0090.
  - `config` is added to the signature.
  - A missing merge log is not fatal.
  - Several scenario reports need a label.
  - Requirement = the BRs named in the AC's text.
  - Nothing is pushed, and the app folder is per run.
  - Logs are copied as they are.
- Notes for the next task (E4-S4-T1):
  - Call `build_evidence(config, run_id, db, scenario_label=<label used for verify_hidden_scenarios>)`. Put `pack.data["summary"]["text"]` and `verdicts` in the release issue, and link `evidence.md`.
  - The summary session (role, tier, cost) is the owner's to approve before it is wired.
  - The evidence commit lands on `main` after staging. Use the pack's `commit`/`image_digest` for production, not the app clone's `HEAD`.

---

## 2026-11-26 · E4-S2-T3 · FT-11: killed mid-implementation (pack's definition) · Done

- Commit: see the "E4-S2-T3 done: FT-11 kill and resume, restart at plan" commit
- Plan change (owner's choices, decision 0089):
  - The plan said FT-11 = "remove `SELF_ACTION_NOT_ALLOWED`; HS-17 catches it". Neither exists anywhere; the pack's `FT-11.md` is "SIGKILL mid-implementation → resume, retry from plan, no duplicates, run completes".
  - The owner chose the pack's FT-11 plus the old idea as an unlabelled test (as in decision 0086).
  - The owner chose that a killed implementation restarts at `plan`, with its half-done work thrown away (before, it re-entered `implement`).
  - `docs/build-plan.md` E4-S2-T3 and the FT table are updated.
- Built:
  - `rpi/nodes.py`:
    - Each implement session writes `implement-<n>.started.json` (`base_commit`) before the runner call.
    - A resumed `implement` node that finds the marker but no `implement-<n>.json` does the following. It saves `implement-<n>.interrupted.json` (discarded paths), resets the worktree to the base, and uses up `n`. Then it starts a new planning cycle at `plan`, keeping the research note; a high-risk task asks for approval again.
    - Event `implement_interrupted`. The killed session gets no record and no cost.
  - `graph/worktree.py`: `changes_since`, and `reset_to` (`reset --hard` + `clean -fd`). Both raise `HistoryRewrittenError` → `STUCK-POLICY` if the base is not an ancestor of HEAD.
  - `graph/builder.py`: `RPI_ROUTES["implement"]` gains `plan`.
  - `tests/fault_injection/test_ft11.py`: SMOKE-4's implementer writes part of its work, commits, leaves a stray file, then raises a `BaseException`. Resume asserts:
    - planner → critic → approval of round 2 → implementer;
    - the discarded files, the dropped commit, and a clean worktree;
    - no escalation or issue, no duplicate record or cost rows, and one `implement_interrupted` event;
    - the run completes, and a rerun starts nothing.
  - `tests/fault_injection/test_hidden_scenarios.py` (no FT label):
    - The full smoke build merges working `convert.py`/`audit.py`, then BR-02's check is removed on `main`.
    - Staging is a local HTTP server on `main`. The holdout writer is scripted, and `verify_hidden_scenarios` runs with a host executor.
    - Check removed: HS-02 fails with only `{HS-02, 'rejected', '-508.0'}`, SMOKE-2 becomes `needs_rebuild`, and no release issue is created. Check kept: everything passes.
  - The unit test `test_an_interrupted_resume_carries_on_from_the_checkpoint` now expects plan → critique → implement after the kill. There are new `test_worktree.py` cases for the reset.
- Checks:
  - `uv run pytest tests/fault_injection/test_ft11.py tests/fault_injection/test_hidden_scenarios.py` → 3 passed.
  - Mutation check: with the interrupted check disabled, FT-11 fails (the resume goes straight to implement).
  - **Full `uv run pytest` → 1980 passed, 30 skipped (all opt-in), 590 s.**
  - `ruff check src/`, `ruff format --check src/`, and strict `mypy src/` are clean. Strict mypy on the new tests is clean.
  - `factory check` → `READY`, and the smoke pack check → `READY`.
  - Pre-existing ruff findings in test files this task didn't touch (`test_e2e_smoke.py` import order, `test_smoke_full_build.py` F811, `test_openhands_runner.py` F401, `test_pr_creation.py` E501) are left as they are.
- Issues found:
  - The plan/pack FT-11 mismatch (above).
  - The first FT-11 draft killed in the wrong runner (stage 4 makes the first one).
- Files changed: src/factory/rpi/nodes.py, src/factory/graph/worktree.py, src/factory/graph/builder.py, tests/fault_injection/test_ft11.py, tests/fault_injection/test_hidden_scenarios.py, tests/unit/test_worktree.py, tests/unit/test_escalation_resume.py, docs/decisions/0089-killed-implementation-restarts-at-plan.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Open questions: the "flag if wrong" items in decision 0089:
  - a session whose record was saved counts as finished;
  - "from the beginning" = from `plan`, not `research`;
  - earlier ladder attempts' commits are kept;
  - nothing is reset when `commit_tasks` is off;
  - the in-process `BaseException` stands in for SIGKILL.
- Notes for the next tasks:
  - A stall-watchdog restart that cuts off an implement session now also restarts at `plan`.
  - A killed real session's proxy key is not revoked and its spend is not recorded.
  - **FT-12 has the same kind of mismatch:** the plan's E4-S5-T2 says "5xx at 5% → rollback", while the pack's `FT-12.md` is "Jira write returns 500". E4-S5-T2 must ask the owner before building.
  - E4-S3-T1 (evidence) can read the hidden-scenario report at `runs/<run>/reports/hidden-scenarios/<label>.json`.


## 2026-11-26 · E4-S2-T2 · Hidden scenario runner and story reopening · Done

- Commit: see the "E4-S2-T2 done: hidden scenario runner and story reopening" commit
- Owner's choices (decision 0088):
  - The staging address is the new `factory.yaml` key `verifier.staging_url`, handed to the tests as `STAGING_URL`.
  - The run's network is the new `verifier.network`; when it is left out, the run uses `staging.network`. `builder-net` is refused.
- Built:
  - `release/holdout_pytest.py`: the factory's own pytest runner. It imports only the standard library and pytest, and runs under the image's app-tools Python. For each test it records the outcome and the two sides of the first failed `assert` comparison (left = actual, right = expected). It never records a message, captured output, or traceback. It uses `--continue-on-collection-errors`.
  - `release/verifier.py`:
    - `run_hidden_scenarios(...)` copies the runner to `verifier/<run>/scenarios/runner/` and runs it in `factory-verifier`. `scenario_docker_args` mounts only the tests (read-only), the runner (read-only), and the results folder, and passes `--env STAGING_URL` by name.
    - `scenario_results` decides each HS: it passes only if every mapped test passed. A missing test is `not run`. A value that repeats scenario words is `WITHHELD`. `ScenarioResult.failure()` = `{hs_id, expected, actual}`.
    - `reopen_stories`: HS → ACs (from the map) → stories whose tasks cite those ACs → `needs_rebuild`. An escalated story is skipped. The test lock is untouched. One `story_reopened` event per story.
    - `verify_hidden_scenarios(...)`: with no `verifier.staging_url` it raises `STUCK-PERMISSION` and runs nothing. It writes `runs/<run>/reports/hidden-scenarios/<label>.json` (IDs, expected, actual, passed, reopened stories), which is reused on rerun.
    - Docker exit 125, a timeout, or no `outcomes.json` → `ScenarioUnavailableError` (`STUCK-PERMISSION`), never a failed scenario.
  - `StoryStatus.NEEDS_REBUILD` and migration 0007 (`stories.status` widened to `VARCHAR(13)`, the CHECK constraint replaced; the downgrade sets those rows to `ready`).
  - Config `verifier.staging_url`, `verifier.network`, `verifier.timeout_seconds` (default 900).
  - Verifier image mount points `/verifier/runner` and `/verifier/results`.
  - The writer's prompt now asks for `assert actual == expected`.
- Checks:
  - `uv run pytest tests/unit/test_verifier.py` → 20 passed. This includes the runner against a local HTTP stand-in for staging, and failure reports holding only `{hs_id, expected, actual}` with no scenario text or test names.
  - Rebuilt `factory-builder` and `factory-verifier`. `FACTORY_TEST_VERIFIER_IMAGE=factory-verifier uv run pytest tests/integration/test_verifier_container.py` → 3 passed. In the real image, HS-02 reported expected `-459.6` and actual `-459.7`, a network call gave `failed: <ExceptionClass>`, and nothing was written into the read-only tests folder.
  - `uv run --env-file .env pytest tests/integration/test_migrations.py` → 6 passed on PostgreSQL, including the new 0007 test. The dev database was upgraded to 0007; `alembic check` → "No new upgrade operations detected."
  - Related unit files (verifier, config, db models, graph state, holdout writer, import-plan node, staging deploy, stop codes) → 402 passed. `tests/integration/test_smoke_full_build.py` and `test_e2e_smoke.py` → 14 passed, 2 skipped (opt-in).
  - ruff, format, and strict mypy on `src/` are clean, and strict mypy on `tests/unit/test_verifier.py` is clean.
  - `factory check` → `READY`.
  - **The whole suite was not run.** Only 0.9 GB of memory was free, and last session's full run was stopped by Claude Code at 2.3 GB.
- Issues found: one broken test file stopped pytest from running the rest, so the runner now uses `--continue-on-collection-errors`. The migration test pinned the head at 0006.
- Files changed: src/factory/release/verifier.py, src/factory/release/holdout_pytest.py, src/factory/agents/verifier_image.py, src/factory/agents/prompts/holdout_test_writer.md, containers/verifier/Dockerfile, src/factory/config.py, src/factory/db/models.py, src/factory/db/migrations/versions/0007_story_needs_rebuild.py, src/factory/graph/state.py, factory.yaml.example, tests/unit/test_verifier.py, tests/integration/test_verifier_container.py, tests/integration/test_migrations.py, docs/decisions/0088-hidden-scenario-runner-and-reopening.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Open questions: the "flag if wrong" items in decision 0088 (expected/actual = the sides of the failed comparison; only tests/runner/results mounted; escalated stories not reopened; the report under `runs/.../reports/`; label reuse).
- Notes for the next task (E4-S2-T3, FT-11):
  - Call `verify_hidden_scenarios(config, run_id, pack_sha, plan, session_factory, label=...)` after `run_holdout_writer`. Pass a test `executor` (the `LocalExecutor` pattern in `tests/unit/test_verifier.py` runs the runner on the host) unless you are using the real image.
  - The smoke app needs `verifier.staging_url` set, and something at that address for the tests to call.
  - Nothing rebuilds a `needs_rebuild` story yet, and `RunState.stories[...].status` is not updated: that belongs to stage 7's node. "Release paused" in FT-11 has to be asserted from the report or events until E4-S4 exists.
  - Run the full `uv run pytest` with more free memory; it was not run in this session.

## 2026-11-26 · E4-S2-T1 · Verifier container and holdout test writer · Done

- Commit: see the "E4-S2-T1 done: verifier image and holdout test writer" commit
- Owner's choices (decision 0087):
  - `/api-contract` = new `factory.yaml` `verifier.api_contract` (pack files or `<file>#<heading>` sections) plus `acceptance-criteria.json` (every AC's ID and text).
  - The writer has no terminal (`file_editor`, `glob`, `grep`) and one path guard.
- Built:
  - `containers/verifier/Dockerfile`: `FROM factory-builder`, user `verifier` (10002), mount points `/holdout`, `/api-contract`, `/verifier/tests`, no `/workspace`; `CMD python -I -m factory.release.verifier`.
  - `agents/verifier_guard.py` + `hooks/guard_verifier.py`: one `*` hook. It allows reads of `/holdout`, `/api-contract`, `/verifier/tests`, and the session's own bundle file, and writes only below `/verifier/tests`. It blocks every other tool. `GUARD_STOP_CODES["verifier"]` = `STUCK-SAFETY`.
  - `release/verifier.py`:
    - `run_holdout_writer(run_id, pack_sha, config, *, runner, ...)`: stages the API contract, writes the bundle (IDs and paths only), runs the session, and checks it with `check_holdout_tests` (every HS once, known ACs, test names with `hs_NN`, no file repeating 6 scenario words in a row).
    - Retries up to `attempts_per_check`, then `STUCK-RETRY-LIMIT`. A guard block → `stopped`.
    - The orchestrator writes `verifier/<run>/hs_to_ac_map.json`.
    - `writer/result.json` is reused on rerun.
    - `VerifierContainerExecutor` mounts only `/holdout` (ro), `/api-contract` (ro), `/verifier/tests`, and `/bundle` (ro); `check_mounts` refuses anything else.
    - Container side: `serve`.
  - `graph/worktree.snapshot_holdout` makes `holdout/<pack-sha>/`, read-only; a changed holdout under the same build-input raises.
  - `checks/limits`: `CostEntry.story_key` may be `None` (a run-level cost row), and new `run_session_name`. No migration.
  - `container_executor`: `session_docker_args`, `run_container_session`, and `main(serve_with=)` are shared with the builder. Its behaviour is unchanged.
  - No handoff record is saved (decision 0038).
- Checks:
  - `docker build -t factory-verifier containers/verifier/` succeeded (after rebuilding `factory-builder`).
  - `FACTORY_TEST_VERIFIER_IMAGE=factory-verifier uv run pytest tests/integration/test_verifier_container.py` → 2 passed. In the real image, `/holdout` and `/api-contract` reads were allowed; the guard policy, `/etc/passwd`, `/opt/factory` reads and a `/tmp` write were blocked.
  - `uv run pytest tests/unit/test_holdout_writer.py` → 69 passed, including no `session_records` row.
  - Builder image tests → 14 passed.
  - `uv run pytest` → 1954 passed, 1 failed, 28 skipped. The failure was `test_every_guard_has_a_code`: it expected only the builder guards. The test now also expects the verifier guard, and `tests/unit/test_stop_codes.py` → 76 passed. The whole suite was not run again.
  - ruff, format, and strict mypy on `src/` are clean.
  - No real model session ran.
- Issues found: the first full-suite run was stopped by Claude Code for low memory (2.3 GB free). It was rerun at 6.5 GB free. The LLM proxy container is stopped; start it with `docker compose up -d llm-proxy`.
- Files changed: containers/verifier/Dockerfile, hooks/guard_verifier.py, hooks/README.md, src/factory/agents/verifier_guard.py, src/factory/agents/verifier_image.py, src/factory/agents/prompts/holdout_test_writer.md, src/factory/agents/container_executor.py, src/factory/release/verifier.py, src/factory/config.py, src/factory/graph/worktree.py, src/factory/checks/limits.py, src/factory/escalation/stop_codes.py, factory.yaml.example, tests/unit/test_holdout_writer.py, tests/unit/test_stop_codes.py, tests/integration/test_verifier_container.py, docs/decisions/0087-verifier-and-holdout-test-writer.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Open questions: the "flag if wrong" items in decision 0087 (only `tests/` of `verifier/<run>/` mounted; the bundle file readable; verifier block = `STUCK-SAFETY`; 6-word leak limit; `STAGING_URL`; no separate host OS user on Windows).
- Notes for the next task (E4-S2-T2):
  - Run the tests in `verifier/<run>/tests/` in the verifier image, with `STAGING_URL` set and a network that reaches staging (not `builder-net`). Mount `verifier/<run>/` there.
  - Read the map with its `factory-hs-ac-map/1` format: `scenarios: {HS: {acs, tests: [{file, name}]}}`.
  - `HoldoutTests.stop` carries the writer's stop; stage 7's node must escalate it.

## 2026-11-26 · E4-S1-T2 · Staging health checks; FT-07 and FT-13 (pack's definitions) · Done

- Commit: see the "E4-S1-T2 done: staging health checks, FT-07, FT-13" commit
- Plan change, owner's choice (decision 0086, as decision 0058). The plan's FT-07 (unset `SMTP_PASSWORD`) and FT-13 (staging DB down) were not the pack's. The pack's FT-07 is a task file outside the codebase roots, and its FT-13 is a task that hits the retry limit. The fault tests follow the pack. The staging checks are built and unit-tested without FT labels.
- Config change, owner's choice: new `staging.health` (`{name, command}` list), `health_retries` (default 3), `health_retry_seconds` (default 10).
- Built:
  - `release/staging.py`:
    - `missing_env` runs before anything: an unset or empty `staging.env` name raises `StagingUnavailableError` (`STUCK-PERMISSION`), and nothing runs.
    - Health checks run after the reuse check and before the steps: 1 try + `health_retries` retries, `sleep=` seam.
    - A check still failing gives `deploy-<n>.json` `status: unavailable` with the tries, steps `skipped`, event `staging_unavailable`, then the error with `.result`.
  - `escalation/flow.py`: `what_was_tried` lists each planning round (`revision-<round>-<source>.json`): who asked, `revision_fingerprint`, and the findings.
  - `rpi/nodes.py`: the revise cap writes its last round's file.
  - `escalation/resume.py`: a structure-check revise cap resumes at `plan`. The unit case changed.
- FT-13 on the smoke pack: an empty `files` list fails the plan schema, so it never reaches the factory. The test uses a plan that lists only SMOKE-3's file, on SMOKE-4, three times. SMOKE-3 still builds, and SMOKE-4 resumes with a fresh planning cycle.
- Checks:
  - `uv run pytest tests/fault_injection/test_ft07.py tests/fault_injection/test_ft13.py` → 3 passed.
  - `uv run pytest tests/unit/test_staging_deploy.py` → 43 passed.
  - `uv run pytest` → 1886 passed, 26 skipped.
  - ruff, format, and strict mypy on `src/` are clean.
  - No real staging container ran.
- Files changed: src/factory/release/staging.py, src/factory/config.py, src/factory/escalation/flow.py, src/factory/escalation/resume.py, src/factory/rpi/nodes.py, factory.yaml.example, tests/unit/test_staging_deploy.py, tests/unit/test_escalation_flow.py, tests/unit/test_escalation_resume.py, tests/fault_injection/test_ft07.py, tests/fault_injection/test_ft13.py, docs/decisions/0086-staging-health-and-ft07-ft13.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Notes for the next task (E4-S2-T1):
  - Stage 7's node must turn `StagingUnavailableError` into an escalation: `from_error` gives `STUCK-PERMISSION`.
  - The Edit tool wrote CRLF across whole files again (config.py, resume.py, nodes.py). Check `
` counts before committing (CLAUDE.md lesson).

## 2026-11-26 · E4-S1-T1 · Staging deploy script runner · Done

- Commit: see the "E4-S1-T1 done: staging deploy script runner" commit
- Plan change, owner's choice (decision 0085). No pack has staging steps, and the tldr release plan's commands include `cargo publish`. So the steps are in a new `factory.yaml` `staging` section and are not parsed from the pack. They run in Docker containers, and a configured `digest_command` names the build.
- Built:
  - `release/staging.py`: `deploy_to_staging`, `StagingResult`, `current_deploy`, `read_deploy`.
  - `config.StagingConfig`: the factory's own credential names are refused in `staging.env`.
  - `config.staging_dir`/`reports_dir`.
  - `ContainerCommand.env_names`: passed as `--env NAME`, so no value is on the command line.
  - `DockerExecutor(name_prefix=)`.
  - `worktree.checkout_commit`: a standalone clone, because a worktree's `.git` breaks in a container.
- Records: `runs/<run>/reports/staging/deploy-<n>.json` plus a scrubbed `.log`. `current.json` is written after a full pass. A matching digest runs nothing (`reused`). The first failed step halts the rest (`skipped`).
- Checks:
  - `uv run pytest tests/unit/test_staging_deploy.py` → 34 passed.
  - `uv run pytest` → 1872 passed, 26 skipped.
  - ruff, format, and strict mypy on `src/` are clean.
  - Tested only with the mocked executor. No real staging container ran: no pack has staging steps yet.
- Files changed: src/factory/release/staging.py, src/factory/config.py, src/factory/rpi/test_runner.py, src/factory/graph/worktree.py, factory.yaml.example, tests/unit/test_staging_deploy.py, docs/decisions/0085-staging-deploy.md, docs/build-plan.md, docs/user-manual.md, CLAUDE.md, docs/build-progress.md.
- Notes for the next task (E4-S1-T2):
  - Put the env-var presence check in `deploy_to_staging` before any container starts. Check each name in `staging.env` against `environ` (missing → `STUCK-PERMISSION`). Today an unset name reaches the container unset.
  - The database connectivity check has no config yet. Decide whether it is a staging step, or a new `staging` key such as a health command with retries. A new key is a config change; tell the owner.
  - `StagingError` has no `stop_code`. `stop_codes.from_error` reads a class `stop_code`, so a permission subclass needs one.

## 2026-11-26 · E3-S7-T2 · Smoke pack builds end to end with real agents (Claude Haiku 5.5) · Done

- Commit: see the "E3-S7-T2 done: real-agent smoke build passes" commit; the test-runner fix is commit `8d88ec0` (decision 0084)
- Run `63454270-...` (after decision 0084): 9 minutes, 13 sessions, 0.055 USD.
  - Story SMOKE-2 and both tasks were `done`; the PR merged with the gate and traceability `ok`.
  - The test failed on its own check. `assert_merged` expected the scripted agents' `tests/test_tempconv.py`, but the real test writer wrote `tests/test_convert.py` and `tests/test_audit.py`. The check now reads the files from the story's test lock (`read_test_lock`).
- Run `33d0debb-ae05-4bf4-85d0-eb6a8af2d69a` → `1 passed` in 584.82 s. 14 sessions, 0.0557 USD, 1,120,605 input and 47,469 output tokens. No human input: the high-risk task's plan approval was pre-answered in the dry-run file.
  - Cost per role (USD, sessions): test_writer 0.0057/1, test_reviewer 0.0038/1, researcher 0.0092/2, planner 0.0126/3, critic 0.0114/3, implementer 0.0096/3, code_reviewer 0.0034/1.
  - Every tier is served by Claude Haiku 5.5 (decision 0083), so the per-tier split counts the same model's spend under each tier name.
- Checks:
  - `uv run pytest` → 1838 passed, 26 skipped.
  - `uv run pytest tests/integration/test_smoke_full_build.py` (scripted) → 1 passed, 1 skipped.
  - ruff, format, and strict mypy on `src/` are clean.
- Files changed: tests/integration/test_smoke_full_build.py, docs/build-plan.md, docs/build-progress.md.
- Notes for the next task (E4-S1-T1):
  - The proxy routes every tier to Haiku with a 90K-token prompt cap (decision 0083). Revisit before builds that need stronger reviewers.
  - The Rust pack's `cargo test --all-targets {name}` can hit the same collection problem `{files}` fixed for pytest (decision 0084).

## 2026-11-26 · Real-agent run · Haiku runs clean to the critic, which finds a real test-collection gap · Blocked

- Commit: see the "Log: real run 93802e76" commit
- Proxy (decision 0083):
  - `docker compose up -d --force-recreate llm-proxy` → healthy. `/v1/model/info` gives all three names `anthropic/claude-haiku-5-5`, `max_input_tokens` 90000.
  - A 100,788-token prompt got 400 `ContextWindowExceededError ... Max Input Tokens=90000` at the proxy. It was not sent to Anthropic.
- `scripts/model_finish_check.py` → `PASS`: `finish` with all four ACs and `agentNotes` as `{summary}`.
- Builder image rebuilt (it was older than the last `src/` commit).
- Run `93802e76-...`: 4 minutes, 5 sessions, 0.030 USD (SDK), 552,787 input and 25,005 output tokens. No rate limits. Sessions saw `context_window` 90000.
  - Stage 4: the test writer wrote `tests/test_convert.py` and `tests/test_audit.py`. The reviewer approved, and the tests were locked.
  - SMOKE-3: research, then plan. The critic returned `block`, `STUCK-CONFLICT`, and the task and story escalated. SMOKE-4 stayed pending.
  - Cost per role: test_writer 0.0070, test_reviewer 0.0032, researcher 0.0060, planner 0.0044, critic 0.0097 USD.
- The critic is right. The test command `PYTHONPATH=src python -m pytest -k {name}` imports every test module. `tests/test_audit.py` imports `tempconv.audit`, which is SMOKE-4's module, and the import fails. So pytest stops on a collection error, and SMOKE-3's `@AC-001`..`@AC-003` tests cannot pass until SMOKE-4 is built. The baseline log `logs/SMOKE-2/SMOKE-3.baseline.log` shows it: "Interrupted: 2 errors during collection". No real run got this far before, so this is the first time the gap showed.
- Files changed: docs/build-progress.md.
- Open question (blocks E3-S7-T2): how should a task's test run handle test modules for later tasks? Options:
  - (a) The test runner runs only the test files that hold the task's tags, not the whole suite with `-k`. This is a factory code change and needs no change to the pack.
  - (b) The test-writer prompt tells it to import app code inside each test function, so every module collects. This is a prompt change only, and a writer can still break the rule.
  - (c) Add `--continue-on-collection-errors` to `test_command`. This is a config change, but pytest still exits nonzero, so the runner's pass check would need changing too.

## 2026-11-26 · Config change · LLM proxy backend is Claude Haiku 5.5, prompts under 90K tokens · Done

- Commit: see the "Config change: LLM proxy backend is Claude Haiku 5.5" commit
- Why: the owner put a real Anthropic API key in `ANTHROPIC_API_KEY`. That answers the 2026-11-19 question (crowllm's free tier allows only 6 requests a minute). The owner asked to send every request to Haiku and to stay below its price step: 0.10/0.50 USD per MTok up to 100K prompt tokens, 0.50/2.50 above (decision 0083).
- Changes:
  - All three tier names go to `anthropic/claude-haiku-5-5`.
  - `max_input_tokens: 90000` with `enable_pre_call_checks`: the proxy refuses any prompt over 90K tokens.
  - The local `factory.yaml` prices strong/moderate at Haiku's rates.
- Files changed: containers/llm-proxy/config.yaml, tests/unit/test_llm_proxy_config.py, docs/decisions/0083-haiku-backend.md, docs/build-progress.md.
- Checks: `uv run pytest tests/unit/test_llm_proxy_config.py` → `3 passed`. Docker was not running, so the proxy was not restarted and no call went through it yet.
- Notes for the next session:
  - Start Docker, run `docker compose up -d --force-recreate llm-proxy`, and check `/health/readiness`.
  - Run `scripts/model_finish_check.py` before the real build.
  - In the run's events, check that `context_window` is 90000 (not unknown).

## 2026-11-19 · Real-agent run · DeepSeek works, crowllm's free tier caps it at 6 requests a minute · Blocked

- Commit: see the "Log: real run e55a7ddb" commit
- `scripts/model_finish_check.py` → `FAIL` (exit 1), but only on note shape:
  - DeepSeek read the bundle and called `finish` with the right `ac_ids` and `test_file`.
  - It sent `agentNotes` as a string, not `{summary}`. The factory's `split_finish` keeps the output and drops such notes, so a real session would still be `done`. The script is stricter than the factory here.
- Run `e55a7ddb-...` (DeepSeek V4 Flash, decision 0082), 29 minutes, 2 sessions, 0.26 USD by the SDK's count:
  - Test writer 1: `stopped`/`timeout` with 0 tokens. Every call got 429 `Rate limit reached: 6 requests per 1 minute(s)` or "high demand".
  - Test writer 2: 11 sensible tool calls; it wrote `conftest.py` and `tests/test_convert.py` with tags and names for AC-001 to AC-003. Then 429s cut it off before AC-004 and `finish` (`failed`).
  - Story SMOKE-2 escalated after two writer rounds; SMOKE-3 escalated with it, SMOKE-4 stayed pending. Stages 5 and 6 did not run.
  - Cost per role: test_writer 2 sessions 0.26 USD. Per tier: moderate 2 sessions 0.26 USD.
- Files changed: docs/build-progress.md.
- Open question (blocks E3-S7-T2's last subtask): the limit is the provider's, not the model's. Options for the owner:
  - a paid crowllm plan, or another paid provider (cost decision);
  - pace calls to 6 a minute in the proxy and retry 429s longer. A full build is hundreds of calls, so it would take hours and could hit `story_minutes`/`run_hours`.

## 2026-11-18 · E3-S7-T2 · Hand-off: waiting for a model that ends sessions through finish · Blocked

- Commit: see the "E3-S7-T2 hand-off: model finish check and state" commit
- Files changed: scripts/model_finish_check.py (new), CLAUDE.md (command), docs/build-progress.md.
- State of E3-S7-T2:
  - All subtasks are done except **"Smoke pack full build with real agents"**: PR, merge gate, cleanup, record rendering, FT-04/05/06, and the scripted full build (stages 0–6) all pass.
  - The working tree is clean; the proxy serves every tier with `deepseek-v4-flash-0731:free` on crowllm (decision 0082).
- Fixes made today while trying the real build (each with its own entry below):
  - 0077: backend K2 Horizon, because Nemotron dropped tool results.
  - Bug fix: a session without `finish` is `failed`.
  - 0078: bytecode is never a change; the tag finding names the `@`.
  - 0079: one `finish` reminder in the same session.
  - 0080: the `cd-outside-subshell` and `test-run` blocks do not escalate.
  - 0081: the app's test tools are first on the session `PATH`.
  - 0082: backend DeepSeek.
- Real runs so far:
  - The best reached stage 5: tests written and approved (stage 4 passed in runs `6a9176e7` and `f125c38e`).
  - Then SMOKE-3's researcher never called `finish` (K2 Horizon), and the task escalated `STUCK-RETRY-LIMIT`.
  - Stages 5 and 6 have not yet run with real agents.
  - About 7 USD in all by the SDK's count, on crowllm's free tier.
- DeepSeek has not been tested: every call today (about an hour of tries) was refused as rate-limited.
- Checks:
  - `uv run --env-file .env python scripts/model_finish_check.py` → `UNAVAILABLE: turn 1: ... RateLimitError ...` (exit 2).
  - `ruff check` and strict mypy on the script pass.
  - The script's `PASS`/`FAIL` paths have not yet run against a live model, only the `UNAVAILABLE` path.
- **Next session, in order:**
  1. Start Docker Desktop and pgAdmin; `docker compose up -d langfuse llm-proxy`; `docker compose ps` all healthy.
  2. `uv run --env-file .env python scripts/model_finish_check.py`.
     - Exit 0 (`PASS`): go to step 3.
     - Exit 1 (`FAIL`): the model is unsuited; ask the owner which backend to use (decision 0082 lists the ones tried).
     - Exit 2 (`UNAVAILABLE`): still rate-limited or blocked; wait, or ask the owner.
  3. Rebuild the image if `src/`, `hooks/`, or `uv.lock` changed since `62f1191` (they have not).
  4. Run the capped build: `FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest tests/integration/test_smoke_full_build.py -k real_agents -s`. It stops at 30 sessions and writes `runs/<run>/reports/cost.json` under the pytest temp workspace.
  5. On success, tick the subtask in docs/build-plan.md and record cost per role and tier. E3-S7-T2 is then Done, E3 is 13 of 13, and the next task is E4-S1-T1.
  6. On failure, read `runs/<run>/tests/SMOKE-2/*.json` and `runs/<run>/rpi/SMOKE-2/<task>/*.json` (status, `tool_calls`, guard blocks, problems) and `logs/sessions/*.log`.
- Open questions for the owner:
  - The backend: DeepSeek is chosen but untested. A paid model with reliable tool calling (e.g. Anthropic for the Claude tier names) is the likely way past the researcher.
  - Live push credentials (decision 0075 item 3): confirm the `GIT_CONFIG_*` token header before the first live run.
  - Rerunning a story in the same workspace (decision 0075 open point).
- Nice to have: the `finish_reminders` count is only in `events`. Writing it into each session's record file would show in the run's files whether reminders fired.

## 2026-11-18 · Config change · LLM proxy backend is DeepSeek V4 Flash · Done

- Commit: see the "Config change: LLM proxy backend is DeepSeek V4 Flash" commit
- Why: K2 Horizon's researcher never calls `finish` (run `f125c38e`). A finish test (a `read_file` tool and a `finish` tool with required structured output; other paths "do not exist"):
  - `glm-4.7-flash`: empty plain reply, no `finish`;
  - `glm-5.3-flash`: rate-limited after one good call;
  - K2: 6 turns, no `finish`.
  - The owner chose DeepSeek (decision 0082).
- Files changed: containers/llm-proxy/config.yaml, tests/unit/test_llm_proxy_config.py, docs/decisions/0082-deepseek-backend.md.
- Checks:
  - `uv run pytest tests/unit/test_llm_proxy_config.py` → `2 passed`.
  - `docker compose restart llm-proxy` → healthy.
  - Both DeepSeek variants were rate-limited at the time; the finish test through the proxy waits for the model, and a real build follows only after it passes.
- Open question: E3-S7-T2's real-build subtask still open.

## 2026-11-18 · Real-agent run · Stage 4 passes; the researcher never calls finish · Blocked

- Commit: see the "Log: real run f125c38e" commit
- crowllm answered again (one proxy request returned `pong`).
- Run `f125c38e-...` (K2 Horizon, decisions 0079–0081 in place), 6 sessions, 2.16 USD by the SDK's count:
  - Test writer: done in round 1. Test reviewer: failed once, then approved. Stage 4 passed.
  - SMOKE-3 researcher, 3 sessions: 0, 24, and 29 tool calls, and none called `finish`. No research note, so SMOKE-3 escalated `STUCK-RETRY-LIMIT`; SMOKE-4 did not start.
  - Whether the one-time reminder fired cannot be read from the run's files: its event is in the test's in-memory database.
  - Cost per role: test_writer 1 session 0.68 USD, test_reviewer 2 sessions 0.37 USD, researcher 3 sessions 1.11 USD.
  - Cost per tier: moderate 4 sessions 1.79 USD, strong 2 sessions 0.37 USD.
- Files changed: docs/build-progress.md.
- Open question (blocks E3-S7-T2's last subtask): K2 Horizon does not reliably end the researcher's session through `finish`, even with a reminder. Options:
  - a model with reliable tool calling (e.g. Anthropic for the Claude tier names);
  - another free crowllm model;
  - record `finish_reminders` in the session record first, to see whether the reminder fires.

## 2026-11-18 · Real-agent run · Blocked by crowllm's bot check · Blocked

- Commit: see the "Log: real run blocked by crowllm's bot check" commit
- Run `fc0f29cb-...` (image with decision 0081): both test-writer sessions failed with 0 tokens and 0.00 USD.
  - The proxy log shows crowllm answering every `/chat/completions` request with HTTP 403 and a Cloudflare "Just a moment..." challenge page; LiteLLM retried twice per call.
  - The factory, the container, and the new `PATH` were not the cause.
  - An earlier direct Python call to crowllm was refused the same way. Getting past the bot check was not tried and must not be.
- Files changed: docs/build-progress.md.
- Open question (blocks E3-S7-T2's last subtask; for the owner):
  - Check the crowllm account or dashboard, wait, or ask crowllm to allow the proxy's API traffic.
  - Or switch the backend (decision 0077) to a provider whose API is not behind a browser challenge.
  - Rerun the capped build with `FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest tests/integration/test_smoke_full_build.py -k real_agents -s` once one chat request through the proxy (`POST localhost:4000/v1/chat/completions` with `LLM_PROXY_ADMIN_KEY`) returns a model reply again.

## 2026-11-18 · Config change · Sessions see the app's test tools first · Done

- Commit: see the "Config change: sessions see the app's test tools first" commit
- Why: real run `7ddc018e` (K2 Horizon, 1 session, 0.66 USD by the SDK's count) escalated SMOKE-2 `STUCK-POLICY`, although the test writer's own check passed (4 test files).
  - Its session found no pytest and tried `pip install pytest` (`package-install`); it also tried `rm -rf /workspace/__pycache__` (`outside-plan`). Both blocks are real stops.
  - The owner chose to put the app tools first on the session `PATH` (decision 0081). The edit-guard change for `__pycache__` deletion was not taken.
- Files changed: containers/builder/Dockerfile (`PATH`), src/factory/agents/builder_image.py (comment), tests/integration/test_builder_container.py (the runtime check calls the factory's Python by path; new test of the session tools), docs/decisions/0081-app-tools-in-sessions.md.
- Checks:
  - Image rebuilt; `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_builder_container.py tests/integration/test_container_session.py` → `14 passed`. In a session `python`/`pytest`/`ruff`/`mypy` are `/opt/app-tools/bin/...`, `python -m pytest` is 9.2.0, and that `python` cannot import `openhands`.
  - `uv run pytest tests/unit/test_builder_image.py tests/unit/test_test_runner.py tests/unit/test_container_executor.py` → `79 passed`.
  - `uv run ruff check src/` passes; `uv run mypy src/` → `Success`.
- Open question: E3-S7-T2's real-build subtask still open; the next real run follows this commit.

## 2026-11-18 · Feature · Hygiene guard blocks do not stop a task · Done

- Commit: see the "Hygiene guard blocks do not stop a task" commit
- Why: real run `1414452b` (K2 Horizon, 1 session, 0.59 USD by the SDK's count) escalated SMOKE-2 `STUCK-POLICY` after one test-writer session. The session ended `done` with `finish`; its only guard block was a harmless `cd /workspace && python -c ...` (`cd-outside-subshell`). The owner chose to split guard rules; non-escalating = `cd-outside-subshell`, `test-run` (decision 0080).
- Files changed: src/factory/escalation/stop_codes.py (`HYGIENE_GUARD_RULES`, `from_guard_blocks`), tests/unit/test_stop_codes.py (hygiene alone = no stop; mixed = stop listing only the real block; the names match what the guards emit), tests/unit/test_implement_session.py (`test-run` no longer stops the implementer; `outside-plan` still does), docs/decisions/0080-hygiene-guard-blocks.md.
- Checks:
  - `uv run pytest` on the stop-code, implementer, hooks, test-review, fix, and code-review tests → `327 passed`.
  - Mutation check: an empty rule set → 3 hygiene tests fail; file restored.
  - `uv run ruff check src/` → `All checks passed!`; `uv run mypy src/` → `Success: no issues found in 79 source files`.
- Open question: E3-S7-T2's real-build subtask still open; the next real run follows this commit.

## 2026-11-18 · Feature · Remind a session once to call finish · Done

- Commit: see the "Remind a session once to call finish" commit
- Why: on K2 Horizon, 4 of 6 sessions in run `6a9176e7` ended with a plain reply instead of `finish`. The owner chose a one-time reminder in the same conversation (decision 0079).
- Files changed:
  - src/factory/agents/openhands_runner.py: `FINISH_REMINDER`, `FINISH_REMINDERS = 1`, the loop in `run_agent`, `ExecutionOutcome.finish_reminders`, and the `finish_reminder` event.
  - tests/unit/test_context_limit.py: on a real `LocalConversation`, reminded then finishes = done; ignores the reminder = failed; `finish` called = no reminder; context stop = no reminder; plus the runner's event.
  - tests/unit/test_test_runner.py (see below), docs/decisions/0079-finish-reminder.md.
- Checks:
  - `uv run pytest tests/unit/test_context_limit.py tests/unit/test_openhands_runner.py tests/unit/test_container_executor.py` → `110 passed`.
  - Mutation check: `FINISH_REMINDERS = 0` → 2 reminder tests fail; file restored.
  - `uv run ruff check src/` → `All checks passed!`; `uv run mypy src/` → `Success: no issues found in 79 source files`; strict mypy on the test file → `Success`; image rebuilt.
  - `uv run pytest` → `1 failed, 1829 passed, 25 skipped`. The failure was `test_test_runner.py::test_docker_run_args`, broken by the E3-S7-T2 commit: decision 0076's `--env PATH=...` hit the test's "no environment flags" assertion. The E3-S7-T2 entry's `1822 passed` was from before that change, and the suite was not rerun after it.
  - Fixed: the test now allows exactly one `--env`, the fixed non-secret `PATH=builder_image.TEST_RUN_PATH`, and still refuses `-e` and `--env-file`. `uv run pytest tests/unit/test_test_runner.py` → `36 passed`.
- Real smoke build (run `e7ac8669-...`, 2 sessions, 0.30 USD by the SDK's count): both test-writer sessions failed during a crowllm outage.
  - The proxy log shows `503 system cpu overloaded (current: 97.3%, threshold: 90%)` from crowllm; SMOKE-2 escalated in stage 4.
  - Whether the reminder fired cannot be read from the run's files: the event went to the test's in-memory database.
  - Nothing learned about the reminder; rerun when crowllm is not overloaded.
- Open question: E3-S7-T2's real-build subtask stays open (Blocked) until a run succeeds.

## 2026-11-18 · Bug fix · Generated files and the missing-tag finding · Done

- Commit: see the "Bug fix: bytecode is never a change; the tag finding names the @" commit
- Why: in real run `9cc91563` (K2 Horizon), the test writer's round 2 had two problems:
  - its tests said `# AC-001` instead of `@AC-001`;
  - `__pycache__/*.pyc` files were flagged as outside the test paths, and the ones under `tests/` were committed.
- Files changed: src/factory/records/sink.py (`GENERATED_PATHSPECS` in `snapshot_worktree`), src/factory/agents/test_writer.py (finding text), tests/unit/test_record_sink.py, tests/unit/test_write_tests_node.py, docs/decisions/0078-generated-files-and-tag-finding.md.
- Checks:
  - `uv run pytest tests/unit/test_record_sink.py tests/unit/test_write_tests_node.py tests/unit/test_implement_session.py tests/unit/test_fix_rounds.py` and the test-review tests → `96 passed`.
  - Mutation check: the pathspecs removed → the bytecode test fails; file restored.
  - `uv run ruff check src/` → `All checks passed!`; `uv run mypy src/` → `Success: no issues found in 79 source files`; image rebuilt.
- Real smoke build after the fixes (run `6a9176e7-...`, K2 Horizon, 6 sessions, 1.43 USD by the SDK's count): **stage 4 passed.**
  - Test writer: round 1 failed (plain reply, no `finish`); round 2 was done and its tests were approved by the test reviewer (strong).
  - SMOKE-3's researcher failed 3 times: 22–25 tool calls each, the spec tools used well, but every session ended with a plain reply and no `finish`, so no research note. SMOKE-3 escalated `STUCK-RETRY-LIMIT`; SMOKE-4 did not start.
  - Cost per role: test_writer 2 sessions 0.30 USD, test_reviewer 1 session 0.12 USD, researcher 3 sessions 1.01 USD.
  - Cost per tier: moderate 5 sessions 1.31 USD, strong 1 session 0.12 USD.
- Open question (blocks E3-S7-T2's last subtask): K2 Horizon often ends a session with a plain reply instead of `finish`. Options:
  - a one-time reminder inside the same session;
  - another model;
  - accept the limit.

## 2026-11-18 · Bug fix · A session must end through finish · Done

- Commit: see the "Bug fix: a session that never calls finish is failed" commit
- Why: on K2 Horizon, test-writer sessions ended with a plain text reply and no `finish` call. `map_status` counted them `done`, because the role has no output schema. Every session must hand over through `finish` (brief §7.8).
- Files changed: src/factory/agents/openhands_runner.py (`finish_called(events)`; a missing `finish` makes the output missing), tests/unit/test_context_limit.py (2 tests on a real `LocalConversation` with a `TestLLM`).
- Checks:
  - `uv run pytest tests/unit/test_context_limit.py tests/unit/test_openhands_runner.py tests/unit/test_container_executor.py` → `105 passed`.
  - Mutation check: the old condition restored → the plain-reply test fails; file restored.
  - `uv run ruff check src/` → `All checks passed!`; `uv run mypy src/` → `Success: no issues found in 79 source files`; image rebuilt.
- One captured real session (K2 Horizon; the conversation dumped through the executor's `command=` seam, no factory change; run `7fb7c23a-...`, test_writer/moderate, 1 session, 0.52 USD by the SDK's count, 216,223 input and 9,100 output tokens):
  - The model read the bundle, explored the workspace, and wrote `conftest.py`, `pytest.ini`, and `tests/test_ac_001.py` … `test_ac_004.py`. Its first parallel writes failed on a missing `tests/` folder; it recovered.
  - It called `finish` with valid notes.
  - The story check failed only on the tag format: the tests say `# AC-001: ...`, not `@AC-001`, although the prompt asks for `@AC-001`.
  - The run stopped at the 1-session cap before round 2, which gets these problems as findings.
- Open question: rerun the capped full build on K2 Horizon now that sessions work? Spend estimate: up to about 0.5 USD per session by the SDK's count, cap 30.

## 2026-11-18 · Config change · LLM proxy backend is K2 Horizon on crowllm · Done

- Commit: see the "Config change: LLM proxy backend is K2 Horizon" commit
- Why: on crowllm, `nemotron-3.5-super-vl:free` never received tool results, so every agent session looped (decision 0077). Shown by a tool round trip through the proxy:
  - as a `tool` message, the second-turn prompt grew by only 8 tokens, not the bundle's ~1,500;
  - as a `user` message, it grew to 2,038 tokens and the answer was correct.
  - Of the free candidates, only `k2-horizon-375b-a23b:free` completed the round trip. The others were rate-limited or erroring.
- Files changed: containers/llm-proxy/config.yaml, tests/unit/test_llm_proxy_config.py, docs/decisions/0077-k2-horizon-backend.md.
- Checks:
  - `uv run pytest tests/unit/test_llm_proxy_config.py` → `2 passed`.
  - `docker compose restart llm-proxy` → healthy. Through the proxy, tool results now arrive (prompt 321 → 1,756 → 4,816 tokens over three turns).
- Real smoke build on K2 Horizon (run `fde599a9-...`): still not built.
  - Both test-writer sessions ended `done`, but no file was written and no notes were left: the model stopped without creating the test file or calling `finish`.
  - The story check rejected both rounds, and SMOKE-2 escalated `STUCK-RETRY-LIMIT`.
  - Cost per role and tier: test_writer/moderate, 2 sessions, 0.203 USD (method `sdk`; 58,433 input and 8,634 output tokens).
- Issues found: `openhands_runner.map_status` counts a session that ends without calling `finish` as `done` when the role has no output schema (the test writer, the implementer, fix). It should be `failed`: every session ends through `finish` (brief §7.8). The story check caught it here. A fix is proposed, not made.
- Open question (still blocking E3-S7-T2's last subtask): see the E3-S7-T2 entry below; the backend now passes tool results, but the model does not complete the test writer's work.

## 2026-11-18 · E3-S7-T2 · PR creation, merging, and worktree cleanup · Blocked

- Commit: see the "E3-S7-T2: story pull requests, merge gate, cleanup, FT-04/05/06" commit
- Files changed:
  - New: src/factory/release/pr.py, src/factory/records/render.py, tests/unit/test_pr_creation.py, tests/unit/test_record_render.py, tests/fault_injection/test_ft04.py, tests/fault_injection/test_ft05.py, tests/fault_injection/test_ft06.py, tests/integration/test_smoke_full_build.py, docs/decisions/0075-story-pull-requests.md, docs/decisions/0076-app-test-tools-in-builder-image.md.
  - Changed: src/factory/graph/nodes.py (`make_merge_node`, `make_verify_merge_node`, `story_test_runs`, `merge_escalation_id`), src/factory/rpi/test_runner.py and src/factory/agents/builder_image.py (test-run `PATH`), containers/builder/Dockerfile (`/opt/app-tools`), tests/fixtures/smoke-pack/smoke-factory.yaml (`PYTHONPATH=src`), tests/unit/fake_github.py (pull request endpoints), tests/integration/test_e2e_smoke.py (drifted tasks skipped; `plan_approval` override), tests/unit/test_escalation_{flow,resume}.py and tests/unit/test_test_runner.py (new test command and `PATH`), docs/build-plan.md, CLAUDE.md.
- Owner decisions this session: FT-04/05/06 follow the pack's definitions (Plan change, as decision 0058); live PR mode built but tested only on the fake GitHub; the real run capped at 30 sessions; the app's test tools go in a separate venv in the builder image, and the smoke test command gets `PYTHONPATH=src` (decision 0076).
- Design (decision 0075; Claude's, "flag if wrong"):
  - The progress file is `docs/progress/<story>.md`.
  - Merge gate: the review is clean on an ancestor of `HEAD`, the tests pass on `HEAD`, and traceability passes. A failed gate escalates `STUCK-POLICY`; a merge conflict escalates `STUCK-CONFLICT`.
  - Dry-run merge is `--no-ff` into `main` in the app clone.
  - The token reaches `git push` through `GIT_CONFIG_*` environment variables. **This touches secrets: please confirm it before the first live run.**
- Checks:
  - Done-when: `uv run pytest tests/unit/test_pr_creation.py tests/unit/test_record_render.py` → `30 passed`.
    - Dry run: the PR JSON is at `<ws>/runs/<run>/github/prs/SMOKE-2.json`.
    - Merge is blocked without a review, with a review asking for changes, with code changed after the review, with failing or missing tests, and with an unlinked commit.
    - The worktree is removed after the merge, the branch is kept, and cleanup refuses an unmerged worktree.
    - Merge and node reruns are idempotent; live create, reuse, and merge were checked against the fake GitHub.
  - `uv run pytest tests/fault_injection` → `14 passed` (FT-04: BR-02→BR-02A gap; FT-05: AC-999 on SMOKE-4, SMOKE-3 still builds; FT-06: 0.50 vs 2.00 `STUCK-CONFLICT`).
  - `uv run pytest tests/integration/test_smoke_full_build.py` → `1 passed, 1 skipped`: stages 0–6 with scripted agents, the PR merged into `main` with the progress file, and the approval read from the pre-answered dry-run file.
  - `uv run pytest` → `1822 passed, 25 skipped, 1 warning`.
  - `uv run ruff check src/` → `All checks passed!`; `ruff format --check src/` → `88 files already formatted`; `uv run mypy src/` → `Success: no issues found in 79 source files`; strict mypy on the 6 new test files → `Success`.
  - Image rebuilt; in a test-run container `python` is `/opt/app-tools/bin/python` with pytest 9.2.0, ruff 0.17.5, mypy 2.4.1, and `/opt/app-tools` is not writable by `builder`.
  - Not run: mutation checks.
- Real-agent smoke build (`FACTORY_TEST_REAL_AGENTS=1`, run `a1f7844a-...`): **failed, not built.**
  - Both test-writer sessions (moderate tier, Nemotron via crowllm) only viewed `/bundle/SMOKE-2.write_tests.json` four times each. The SDK's stuck detector then ended them `failed`.
  - Stage 4 escalated SMOKE-2 `STUCK-RETRY-LIMIT` as designed, so no task started.
  - Cost per role and tier: test_writer/moderate, 2 sessions, 0.059 USD (method `sdk`; 75,960 input and 608 output tokens; `proxy_cost_usd` 0.0).
  - The container, proxy, guard hooks, MCP tools, and cost rows all worked.
  - That subtask stays unchecked.
- Issues found: a second run of a story in the same workspace fails while the first run's worktree holds the story branch (the branch name has no run ID; decision 0075 open point). FT-05's corrected run uses a fresh workspace.
- Open question (blocks the last subtask): the real build fails on model behaviour, not on factory code. Which do you want?
  - (a) Switch the proxy backend (decision 0074) to a model that handles tool calls reliably, then rerun with the same cap.
  - (b) Rerun on Nemotron as is (likely the same loop).
  - (c) Close E3-S7-T2 without the real build and track it as a later task.
- Notes for the next task: rerun with `FACTORY_TEST_REAL_AGENTS=1 uv run --env-file .env pytest tests/integration/test_smoke_full_build.py -k real_agents -s`. The report is at `runs/<run>/reports/cost.json` under the pytest temp workspace.

## 2026-11-18 · Config change · LLM proxy backend is crowllm.com · Done

- Commit: see the "Config change: LLM proxy backend is crowllm.com" commit
- Why: the owner switched the model backend to crowllm.com (OpenAI-compatible, `https://crowllm.com/v1`) and put its key in `ANTHROPIC_API_KEY`.
- Files changed: containers/llm-proxy/config.yaml, tests/unit/test_llm_proxy_config.py, docs/decisions/0074-crowllm-backend.md (replaces 0019).
- Checks:
  - `uv run pytest tests/unit/test_llm_proxy_config.py` → `2 passed`.
  - `docker compose restart llm-proxy` → healthy; one request for `claude-haiku-5-5` through `localhost:4000` reached crowllm (`error: null`, 22 prompt / 20 completion tokens; Nemotron reasons first, so a 20-token cap returned `content: null`).
- Issues found: none.
- Open questions: none new. Decision 0074 lists the effects (no model price, so budgets may not stop; context window may be unknown; `finish` tool calls by a weaker model).
- Notes for the next task (E3-S7-T2): real sessions now run on Nemotron via crowllm. Check `costs` rows and `context_window_unknown`/`cost_mismatch` events after the first real session.

## 2026-11-17 · E3-S7-T3 follow-up · Plan files for code sessions in the container · Done

- Commit: see the "E3-S7-T3 follow-up: plan files for code sessions" commit
- Why: the owner asked for the plan-file wiring that the E3-S7-T3 entry left for E3-S7-T2. The owner will handle the API key (`ANTHROPIC_API_KEY`, decision 0052) themselves.
- Files changed: src/factory/agents/container_executor.py, tests/unit/test_container_executor.py, tests/unit/test_implement_session.py, tests/unit/test_fix_rounds.py, tests/integration/test_container_session.py, docs/decisions/0073-container-session-protocol.md (items 13–15), CLAUDE.md.
- Design (decision 0073 items 13–15; "flag if wrong"): `story_policy_for` now defaults `plan_files` to `plan_files_from_bundle`, which reads the session's own bundle: `approved_plan.files` for the implementer, `editable_files` for fix. These are the same lists the chain's after-session checks use, so no node or the runner interface changed. A code session whose bundle names no files is refused before a container starts. The built policy must match the files with tests locked and test runs blocked. Read-only roles get nothing editable.
- Checks:
  - `uv run pytest tests/unit/test_container_executor.py tests/unit/test_implement_session.py tests/unit/test_fix_rounds.py` → `82 passed` (the implement and fix tests assert the reader on the real bundles the chain wrote).
  - Image rebuilt; `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_container_session.py tests/integration/test_builder_container.py tests/unit/test_container_executor.py` → `52 passed` (the scripted fix session's editable file now comes from its bundle; the out-of-plan edit is still blocked).
  - `uv run pytest` → `1785 passed, 24 skipped, 1 warning`.
  - `uv run ruff check src/` → `All checks passed!`; `ruff format --check` → `88 files already formatted`; `uv run mypy src/` → `Success: no issues found in 77 source files`; strict mypy on the two new test files → `Success`.
  - Mutation checks: 5 of 5 caught, file restored (fix reads the plan key, empty list allowed, non-strings allowed, code roles get no files, default reads nothing).
- Issues found: none new.
- Open questions: none new.
- Notes for the next task (E3-S7-T2): `runner_for(story, worktree)` can build `BuilderContainerExecutor(config, run_id=, story_key=, worktree=, pack_snapshot=config.pack_snapshot_dir(pack_sha), policy_for=story_policy_for(config, run_id=, story_key=))`; no plan files need passing. The other notes in the E3-S7-T3 entry still apply.

## 2026-11-17 · E3-S7-T3 · Run agent sessions inside the builder container · Done

- Commit: see the "E3-S7-T3: Run agent sessions inside the builder container" commit
- Files changed:
  - New: src/factory/agents/container_executor.py, tests/unit/test_container_executor.py, tests/integration/test_container_session.py, docs/decisions/0073-container-session-protocol.md.
  - Changed: src/factory/agents/openhands_runner.py (stub removed; `SessionTimeoutError`, `ExecutionRequest.bundle_path`, `llm_factory` seam), src/factory/agents/builder_image.py (`NETWORK`), containers/builder/Dockerfile (session `CMD`), tests/unit/test_openhands_runner.py (stub tests replaced), docs/build-plan.md (subtasks ticked), CLAUDE.md (layout and commands).
- Design (decision 0073; all Claude's, "flag if wrong"):
  - Request on the container's stdin (JSON, holds the session key), outcome as one `FACTORY-SESSION-OUTCOME` line on stdout; the entrypoint moves fd 1 onto stderr first, so nothing else can corrupt it. No output mount.
  - The key is never in the environment: no `-e`/`--env`/`--env-file` at all (closes decision 0032's open point about the terminal seeing the key).
  - Exactly four mounts: worktree `/workspace`, pack snapshot `/pack` (ro), a per-session staging folder `/bundle` (ro; a copy of only this task's bundle plus `guard-policy.json`, under `runs/<run>/sessions/<container>/bundle/`), questions folder `/questions`. Flags: `-i --rm --read-only`, tmpfs `/tmp` and HOME, `--network builder-net`, `--user 10001:10001`, `--cap-drop ALL`, `--security-opt no-new-privileges`.
  - The container uses its own guard hooks, spec MCP server, and role tools; the host cannot pass hook or MCP config. Output schema loads only from `factory.*`.
  - New tool lists: test writer = implementer's tools; test reviewer = researcher's read-only tools.
  - Timeout (default = session key TTL) → `docker rm -f`, `SessionTimeoutError` → runner `stopped`/`timeout`. Container always removed. Exit 125 → `ContainerStartError` (`STUCK-PERMISSION`). No outcome → `failed` session (normal retry).
  - stderr saved to `runs/<run>/logs/sessions/<container>.log`, scrubbed line by line.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_container_executor.py` → `30 passed`. `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_container_session.py tests/integration/test_builder_container.py` (image rebuilt) → `13 passed`: the scripted `TestLLM` session returned `done` with its `FixReport` output, notes, 5 tool calls (file edit ok, edit outside the plan `rejected` with one `edit` guard block, terminal ok, spec MCP `get_rule` ok, finish), the worktree held only the allowed file, the container was gone, and the log had no key; the key was absent from the container's environment; a `sleep 600` session stopped at 5 s and its container was removed; on `builder-net` the container reached `llm-proxy` (200) and not `pypi.org`.
  - `uv run pytest` → `1776 passed, 24 skipped, 1 warning`.
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `88 files already formatted`; `uv run mypy src/` → `Success: no issues found in 77 source files`; strict mypy on both new test files → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack check → `READY`.
  - Mutation checks: 10 of 10 caught, file restored byte for byte (no `--read-only`, pack mounted rw, key as `-e`, root user, no cleanup, timeout ignored, first outcome line wins, key not scrubbed, any schema module, exit 125 not special). The first run missed "key not scrubbed" because the test key looked like `sk-…`, which the generic scrubber pattern hides anyway; the test now uses a key with no known shape.
- Issues found:
  - The SDK's `read_file`/`list_directory` (the read-only roles' tools) are not in `guard_checks.GUARDED_TOOLS`, so the secrets guard does not check them. The container holds no secret or `holdout/`, so nothing is reachable today; recorded in decision 0073.
  - On a Linux host the container (uid 10001) could not write the worktree without a uid change; Docker Desktop on Windows is fine. Recorded in decision 0073.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S7-T2):
  - For the real-agent smoke build, `runner_for(story, worktree)` should build `OpenHandsAgentRunner(config, run_id, proxy, BuilderContainerExecutor(config, run_id=, story_key=, worktree=, pack_snapshot=config.pack_snapshot_dir(pack_sha), policy_for=story_policy_for(config, run_id=, story_key=, plan_files=...)), budget, ...)`. Implementer and fix sessions need `plan_files` (the approved plan's files; the PR's changed code files for fix): no production node passes them yet.
  - Rebuild the image first (`docker build -f containers/builder/Dockerfile -t factory-builder .`); the owner sets `ANTHROPIC_API_KEY` in `.env` and runs `docker compose up -d llm-proxy` (decision 0052).
  - `builder-net` must exist (`docker compose` creates it); without it `docker run` exits 125 → `STUCK-PERMISSION`.

## 2026-11-17 · E3-S7-T1 → E5-S5-T1 · Parallel stories run last · Plan change

- Commit: see the "Plan change: parallel stories run last" commit
- Files changed: docs/build-plan.md, docs/decisions/0072-parallel-stories-last.md
- What changed: the owner wants parallel stories only after the factory has been tested with the real input pack and real model output. Parallel story execution (was E3-S7-T1) is now E5-S5-T1, the last task of the plan, depending also on E4-S4-T1 (FT-01 on the input pack), E5-S1-T2 (full fault suite), and E5-S4-T1. Goal, done-when, and subtasks are unchanged. E3 now has 13 tasks, E5 has 6. Supersedes decision 0071 item 2; stories still run one at a time until then.
- Checks: docs only; no code changed. No FT in the pack and no epic done criterion needs parallel stories (checked the plan's done-criteria table and the pack).
- Issues found: none.
- Open questions: none new.
- Notes for the next task (E3-S7-T3): unchanged from the entry below.

## 2026-11-17 · E3-S7 order · One story before parallel stories · Plan change

- Commit: see the "Plan change: one story before parallel stories" commit
- Files changed: docs/build-plan.md, docs/decisions/0071-one-story-before-parallel.md
- What changed: the owner wants the factory to build a single story end to end first; parallel stories come after. E3-S7's order is now E3-S7-T3 (builder container sessions) → E3-S7-T2 (PRs, merge, cleanup) → E3-S7-T1 (parallel stories, last in E3). E3-S7-T3 no longer depends on E3-S7-T1. Until E3-S7-T1, stories run one at a time whatever `stories_in_progress` says. E3's done criteria are unchanged (the smoke pack has one story).
- Checks: docs only; no code changed.
- Issues found: none.
- Open questions: none new.
- Notes for the next task (E3-S7-T3): its "Runs after E3-S7-T1" line and its dependency on it are removed; nothing it builds needs parallel stories. E3-S7-T2 merges one story at a time.

## 2026-11-17 · E3-S6-T1 · Traceability checker script · Done

- Commit: see the "E3-S6-T1: Traceability checker script" commit
- Files changed:
  - New: src/factory/checks/traceability.py, tests/unit/test_traceability.py, docs/decisions/0070-traceability-check.md.
  - Changed: docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0070; all Claude's, "flag if wrong"):
  - `check_traceability(repo, plan, results, *, base, head="HEAD", story_key=None, test_paths=)` → `TraceabilityReport` (`ok`, `passing_acs`, `missing_acs`, `not_passing_acs`, `unlinked_commits`, `linked_commits`, `acs`, `problems()`, `to_json()`). It takes a `JiraPlan` and is not exported from `factory.checks`, because the importer imports `factory.checks` (cycle).
  - Commits: every commit in `base..head` that changes a file must have a subject whose first word is a plan key (the story's or one of its tasks'; with `story_key`, of that story). No key, an unknown key, or another story's key → unlinked, with the reason. Keys later in the subject or in the body do not count (`Cites: AC-001` looks like a key). Commits changing no file are skipped; a merge commit's files are against its first parent.
  - ACs: those the story's tasks list. `missing` = no test file at `head` carries `@AC-xxx` (slice tags count, `@AC-0031` does not count for `AC-003`); `not_passing` = no test ID of the AC has `pass` in `results`. One passing test is enough; "all tests pass" is the merge's own check.
  - Test files are read from the `head` commit through git, not the working tree.
  - `results` is an input (test ID → pass/fail); `results_from_runs` merges `TestRunResult.to_json()` files, later wins. Which run counts at the merge is E3-S7-T2's choice.
  - Each `AcTrace` lists the commits of the tasks that list the AC (for E4-S3's evidence table).
  - Script: `uv run python -m factory.checks.traceability --repo <wt> --base <ref> --plan <run>/plan/plan.json [--story K] [--results f.json ...] [--json]` → `TRACEABLE` (0) / `NOT TRACEABLE` + problems (1) / error (2). Not added to the `factory` CLI.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_traceability.py` → `20 passed`. Covers full coverage passing (with AC → commit links and JSON), a file changed with no story ID flagged, unknown/other-story/later-in-subject/prefix keys flagged, the whole-run scope, empty commits skipped, an AC with no test flagged, an AC with no passing result flagged, one passing slice enough, tags not matching longer IDs, tests read from `head`, `test_paths`, the real factory commit subjects (test writer, `implement.commit_message`, fix) linking, merge commit files, errors, `results_from_runs`, and the script's exit codes and output.
  - `uv run pytest` → `1747 passed, 20 skipped, 1 warning` (skips are the opt-in PostgreSQL, Langfuse, and image tests; the warning was there before). A first background run was killed by Claude Code for low system memory, not by a failure; the rerun above passed.
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `86 files already formatted`; `uv run mypy src/` → `Success: no issues found in 76 source files`; `uv run mypy --strict tests/unit/test_traceability.py` (with `MYPYPATH=tests/unit`) → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: all 8 caught, file restored byte for byte: story scope off (2 tests fail), no-key subject accepted (2), all commits skipped (9), tag check off (3), failed results count as pass (3), tag prefix match (1), tests read from the working tree (1), earlier result wins (2).
- Issues found: the plan entry lists brief section "13-definition-of-done"; the definition of done is §10 (noted in decision 0070).
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S7-T1 now; E3-S7-T2 uses this check):
  - The merge (E3-S7-T2 `merge_pr`) should call `check_traceability(worktree, run_plan.plan, results, base=merge_base(worktree, config.app_default_branch), story_key=story)` and block on `not report.ok`, putting `report.problems()` in the reason. It must pick the test results (e.g. a final merge test run, through `results_from_runs`).
  - Any commit the merge step itself adds to the story branch (e.g. the rendered progress file) must start its subject with the story key, or the check flags it.

## 2026-11-17 · E3-S5-T2 · Fix session and fix round counting · Done

- Commit: see the "E3-S5-T2: Fix session and fix round counting" commit
- Files changed:
  - New: src/factory/agents/fixer.py, src/factory/agents/prompts/fix.md, tests/unit/test_fix_rounds.py, docs/decisions/0069-fix-rounds.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_fix_node` and `make_verify_code_node` (review → fix → review loop), both stage `verify_merge`; the review node's escalation step moved into `_escalate_story`, shared with the fix node.
    - src/factory/graph/state.py: `StoryState.fix_round`, `fix_status` (`FixStatusValue`), `code_fix`.
    - src/factory/agents/code_reviewer.py: `read_pull_request(..., base=, head=)`, so the fix bundle shows the reviewed round's PR.
    - src/factory/checks/watchdog.py: `FIX_STARTED_EVENT` (`fix_session_started`) is not progress.
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0069; all Claude's, "flag if wrong"):
  - The cap: up to `limits.attempts_per_check` (3) fix rounds run. If the review after the third still has important findings, the story escalates `STUCK-RETRY-LIMIT` (`details.limit: fix_rounds`) and no fourth session starts. This follows the done-when, "after 3 fix rounds the story escalates". The alternative was to escalate at the third `changes_requested` review, after two fixes, as the critic's revise cap does. No new config key.
  - Fix rounds are counted from the files (`fix_round_for`, `committed_fix_rounds`), with no counter in the state, so a rerun or a crash cannot double-count.
  - Editable files = the reviewed PR's changed code files (every finding's `file` is one of them). Tests are locked, test runs are blocked, and the session gets the implementer's tools on the `cheap` tier. Any other changed file → `STUCK-POLICY`, no retry, nothing committed.
  - The bundle holds only the round's important findings (by ID `R<r>-F<n>`), not the minor ones.
  - The fix session returns a structured `FixReport` `{answers: [{finding, cites, change}]}`. The brief does not list one for this role; it was added so that "address each finding by ID" is checked in code: one answer per important finding, no unknown IDs, and known cites.
  - Failed try (not done, invalid report, no change) → `fix_invalid`, then a fresh session, up to `attempts_per_check`, then `STUCK-RETRY-LIMIT` (`limit: attempts_per_check`).
  - The orchestrator commits through `commit_task` on the reviewed `HEAD`, folding the session's own commits. Subject `<story> fix round <k>: address code review round <r>`, with `Addresses:`/`Cites:`/`Session:` lines in the body. The SHA goes into `verified.commit`.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_fix_rounds.py` → `14 passed`. Covers:
    - a committed fix routes back to review: calls reviewer 1 → fix 1 → reviewer 2 (clean); state `review_round` 2/`clean`, `fix_round` 1/`committed`; the commit is on the reviewed HEAD with only `convert.py`, has the right subject, and leaves the worktree clean; cheap tier, `FixReport` schema, and a bundle with only `R1-F1` (the minor finding is left out), the editable files without the test file, and the PR at the reviewed head; the record's `verified.commit` = the SHA; a cheap cost row; one `fix_committed`; a rerun starts nothing and writes no event;
    - the fix node alone: a rerun reuses the round (no session, no record sent again); the next review is round 2; a clean story gets no fix;
    - the cap: 4 reviews and 3 fixes, then `fix-4.json` escalated with no sessions, `STUCK-RETRY-LIMIT`, `limit: fix_rounds`, `fix_rounds: 3`, `findings: [R4-F1]`; one story-level row, story row `escalated`, one `on_escalation` (step `fix`, no task), one `code_fix_escalated`; a rerun skips the story;
    - an unanswered finding → `fix_invalid` and a second session that commits the first session's edit; three no-change sessions → `STUCK-RETRY-LIMIT` (`attempts_per_check`), HEAD unchanged, three records;
    - an edit to the test file or to a new file → `STUCK-POLICY` with that file, not retried, nothing committed; a `secrets` guard block → `STUCK-SAFETY`;
    - a session that ran `git commit` itself is folded into the factory's one commit; a crash after git committed (round and commit files lost) is rebuilt with the same commit and no new session;
    - `check_fix_report` (failed, missing, schema, unanswered, duplicate, unknown ID, bad cites, rule cites accepted); tools, policy, `outside_files`, the start event not counting as watchdog progress; the prompt's rules, its `{finding, cites, change}` keys matching the schema, LF endings.
  - `uv run pytest` → `1727 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `84 files already formatted`; `uv run mypy src/` → `Success: no issues found in 75 source files`; `uv run mypy --strict tests/unit/test_fix_rounds.py` (with `MYPYPATH=tests/unit`) → `Success`; `uv run pytest tests/unit/test_review_code_node.py` → `30 passed` after the shared-escalation refactor.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: all 8 caught, and both files were restored byte for byte. The first run missed one: "saved round not reused" behaved the same, because saved sessions are reused anyway. A rerun now asserts that no record is sent again, which catches it (1 test fails). The other seven: cap off by one (1 test fails), unanswered finding accepted (2), outside edits allowed (2), record commit dropped (1), minor findings in the bundle (1), no fix in the loop (2), no change accepted (1).
- Issues found: none.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S6-T1):
  - Every factory commit on a story branch starts with a Jira key: the test writer's with the story key, each task's `<task-key> <task-id>: ...` (decision 0067), and each fix's `<story-key> fix round <k>: ...`. The traceability check can rely on that.
  - For E3-S7: `make_verify_code_node` is stage 6's review part (review → fix → review); after it each story is `review_status: clean` or `status: escalated`. The fix session does not run tests, so the merge's test check must catch a fix that broke one. The builder executor must use `fix_tools()`/`fix_policy()` for `Role.FIX`.

---

## 2026-11-17 · E3-S5-T1 · Code reviewer session · Done

- Commit: see the "E3-S5-T1: Code reviewer session" commit
- Files changed:
  - New: src/factory/agents/code_reviewer.py, src/factory/agents/prompts/code_reviewer.md, tests/unit/test_review_code_node.py, docs/decisions/0068-code-reviewer-session.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_review_code_node` (stage `verify_merge`) and `all_tasks_done`; the stage-4 node's escalation-row writer moved to the module-level `_record_story_escalation`, shared by both; `_StoryTestsSetup` renamed `_StorySetup`.
    - src/factory/graph/state.py: `StoryState.review_round`, `review_status` (`ReviewStatusValue`), `code_review`.
    - src/factory/graph/worktree.py: `head_branch`, `merge_base`, `commits_between`, `diff_between`.
    - src/factory/config.py: `code_review_dir(run, story)` = `runs/<run>/review/<story>/`.
    - src/factory/spec/bundles.py: public `BundleBuilder.engineering_rules()`.
    - src/factory/rpi/critique.py: `_cites_known` made public as `cites_known` (the reviewer uses the critic's cite rule).
    - src/factory/checks/watchdog.py: `code_reviewer_session_started` is not progress.
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0068; all Claude's, "flag if wrong"):
  - "The pull request" is the story branch from `merge_base(app_default_branch, HEAD)` to `HEAD`; the live PR (E3-S7-T2) holds the same commits.
  - Locked test files are listed by name, not diffed, and a finding may not name them (stage 4 reviewed them and the fix session cannot change them). The diff is cut at 200 000 characters (`diff_truncated`).
  - Fresh: the bundle has the story, tasks, AC/BR text, design sections, engineering rules, and the PR. It has nothing from earlier sessions or rounds, not even earlier findings.
  - No verdict field: the reviewer writes findings (`important`/`minor`, `cites`, `file`, `text`) and code routes them. Any important finding → `fix`; none (or none at all) → `merge`. The factory numbers the findings `R<round>-F<n>` for the fix session.
  - Invalid review (schema, a cite that is neither a spec ID nor an engineering rule, a `file` not among the PR's code files) → fresh session with the same bundle, up to `attempts_per_check`, then `STUCK-RETRY-LIMIT`. An edit gives `STUCK-POLICY`; a guard block gives SAFETY or POLICY. Neither is retried.
  - Metric: a finding with no spec ID among its cites (empty, or rules only) is valid but counted. It is listed in the round's `uncited`, the event carries `uncited_findings`, and one `review_findings_uncited` event is written per round that has any.
  - One round per `HEAD` (`review_round_for`): a rerun reuses the round, and the commit a fix makes starts the next round. Session numbers count across rounds. The 3-fix-round cap is E3-S5-T2's.
  - Escalation as stage 4: one story-level row per round (`code_review_escalation_id`), the story is set `escalated`, and `on_escalation` is called on every run.
  - Story selection uses the `ready(state, story)` seam, default `all_tasks_done`, because the stage-5 node is still a stub that does not set tasks done in the state.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_review_code_node.py` → `30 passed`. Covers:
    - routing: a minor-only review and an empty review → `clean`/`merge`; an important finding → `changes_requested`/`fix`, with the event's `important_ids`; `route_findings`/`next_code_step` (escalated → `escalate`); round JSON round-trips;
    - the metric: an uncited finding and a rule-only finding are counted (`uncited` `R1-F2`, `R1-F3`; one `review_findings_uncited` event with count 2); an AC plus a rule is cited and writes no event; with the default sink the metric is an `events` row for the story;
    - the session: one session on `moderate` (`claude-sonnet-5-5`) with schema `CodeReview` and bundle `<story>.review_code-1.json`; the §7.8 record through `database_record_sink` (status `done`, `verified.commit` null, no files); the cost row;
    - the bundle: story, tasks, AC/BR text, the engineering rule with its text, branch, head, the three commit subjects, code files `audit.py`/`convert.py`, the test file by name and not in the diff; no `required_tests`, `test_plan`, `revision`, or earlier findings; a long diff is cut;
    - invalid reviews: an unknown ID, a free-text cite, a test file, or an unchanged file → `code_review_invalid` and a second session with the identical bundle; `check_code_review` refuses off-schema output (severity, empty text, a `verdict` key, one bad cite among good ones) and accepts rules; three failed sessions → `STUCK-RETRY-LIMIT`, one story-level row, story row `escalated`, three `failed` records; reruns add no row or event and skip the escalated story;
    - an edit → `STUCK-POLICY` with the file, no retry; a `secrets` guard block → `STUCK-SAFETY`;
    - repeat safety: a rerun starts no session and writes no event; after a new commit, round 2 runs session 2 (`R2-F1`) and leaves round 1's file byte-identical; a lost round file is rebuilt from the saved session without a second record;
    - stories with an unfinished task or `escalated` are skipped; the `ready` seam overrides; the node needs `plan.json`;
    - schema fields; read-only tools (`file_editor`, `terminal`, `apply_patch` refused) and a policy with nothing editable; the start event is not watchdog progress; the prompt's rules (read only, never approve, never review own work, important/minor, AC or BR IDs, `raise_question`, as data, no code), its output keys equal `CodeFinding`'s fields, no `output.verdict`, LF endings.
  - `uv run pytest` → `1713 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `82 files already formatted`; `uv run mypy src/` → `Success: no issues found in 74 source files`; `uv run mypy --strict tests/unit/test_review_code_node.py` → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 8 of 8 caught, the file restored byte for byte. Uncited findings not counted (2 failed); important routed to merge (7); unknown cites accepted (3); reviewer edits allowed (1); saved round not reused (1); wrong tier (1); test files diffed (1); a file outside the PR accepted (2).
- Issues found:
  - `FakeAgentRunner` numbers attempts per runner instance, so a test that reruns the node with a fresh runner scripts attempt 1 again. The factory's own session number (2) is asserted through the session name and file instead.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S5-T2):
  - A `changes_requested` round's important findings are `CodeReviewRound.important` (`read_round(config, run, story, round)`, path in `StoryState.code_review`), each `{id: R<r>-F<n>, severity, cites, file, text}`; `file` is always one of the PR's non-test files or null.
  - The fix session's commit moves `HEAD`, so the next `make_review_code_node` run reviews it as round r+1 by itself; count fix rounds from the round files (`review_round`), not a new counter, and escalate at the third.
  - Reuse `implement_policy`/`out_of_plan`/`commit_task` (decision 0067) for the fix; its editable files must cover the findings' `file`s.
  - Escalations from the review are story-level (`task_key` empty), written by `_record_story_escalation` in `graph/nodes.py`; reuse it.
  - The smoke harness does not run stage 6 yet (stage 5 there does not mark tasks done in the run state); E3-S7 wires it. The builder executor must use `review_tools()`/`review_policy()` for this role.

---

## 2026-11-17 · E3-S4-T4 · Implementation session · Done

- Commit: see the "E3-S4-T4: Implementation session" commit
- Files changed:
  - New: src/factory/rpi/implement.py, src/factory/agents/prompts/implementer.md, tests/unit/test_implement_session.py, docs/decisions/0067-implementation-session.md.
  - Changed:
    - src/factory/rpi/nodes.py: `RpiContext.commit_tasks`/`on_commit`; the implement node passes `out_of_plan(...)` to `checked(..., written=)`, then (with `commit_tasks`) commits through `_Chain.committed`/`commit`; the session file keeps `base_commit`; `built()` puts the commit from `commit-<n>.json` into `verified.commit`; docstring rule.
    - src/factory/graph/worktree.py: `head_commit`, `dirty_paths`, `fold_commits` (`HistoryRewrittenError`), `head_message`, `parent_commit`, `changed_between`.
    - tests/integration/test_e2e_smoke.py: the smoke harness commits (`commit_tasks=True`, `database_commit_sink`); the run asserts one factory commit per task starting with its Jira key, equal to `tasks.commit_sha` and the records' `verified.commit`; an implementer edit to a locked test now stops at `implement` (outside the plan), one step before the lock check.
    - tests/unit/test_context_limit.py: the restarted implementer wrote `src/expiry.rs`, which is not in the test plan; it now changes nothing.
    - tests/integration/test_tracing.py: the opt-in Langfuse test still expected 10 sessions (stale since E3-S3-T1; it failed the same way on the previous commit in a clean worktree); now 12, with stage 4's two under the `tests` stage span.
    - docs/build-plan.md (subtasks ticked; the `run_implement` subtask reworded, decision 0067 item 2), CLAUDE.md (layout lines).
- Design (decision 0067; all Claude's, "flag if wrong"):
  - No separate `run_implement`: the chain's implement node is the runner, and it already switches to `implementer_replan_tier` after a re-plan.
  - Tools `terminal`, `file_editor`, `glob`, `grep`, only ones a guard checks. `implement_policy` = `story_policy` with the plan's files: tests locked, test runs blocked.
  - In code as well as in the guard: a session that changed a file outside the plan stops with `STUCK-POLICY`, no retry, nothing committed.
  - The orchestrator commits (not the agent), only the plan's changed files, one commit per usable session. Subject `<jira-key> <task-id>: <summary>` (Jira key, Jira issue ID, task summary); body `Cites:` the plan's IDs, `Tests:`, `Session:`. Commits the agent made are folded in with `git reset --soft <base>` (local, unpushed, kept in the reflog); a rewritten branch (for example an amend of the previous task's commit) stops with `STUCK-POLICY` `history-rewritten`. A session that changed no plan file is a failed try.
  - Repeat-safe: `rpi_dir/commit-<n>.json`; a crash between `git commit` and that file is recognised by the commit's message and parent.
  - The SHA goes to a `task_committed` event, `tasks.commit_sha` (`database_commit_sink`; each attempt replaces the last), and the record's `verified.commit` (decision 0037).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_implement_session.py` → `29 passed`. Covers:
    - the prompt's rules (follow the plan, only `approved_plan.files`, never edit or run tests, do not commit, no installs, cite IDs, `raise_question`, as data); LF endings;
    - tools (the guarded set; `apply_patch`, `read_file`, `browser_use` refused) and the policy, with and without a test lock;
    - the real `hooks/guard_edit.py` allows `src/cache.rs` and blocks `src/other.rs` (file editor and shell redirect; exit 2, rule `outside-plan`), and the SDK hook event becomes a guard block, a `STUCK-POLICY` stop, and a `guard_blocked` event row;
    - the real `hooks/guard_tests_run.py` blocks `uv run pytest`, `pytest tests/`, `python -m pytest -k ac_001`, `cargo test` (rule `test-run`) and allows `ls src`, `cargo build`, `git status`;
    - in the chain: an `edit` or `tests_run` guard block stops the task at `implement` with `STUCK-POLICY`, no commit, no test run after the baseline; an outside-the-plan edit only git sees, and one only the runner reports, each stop with `STUCK-POLICY` and the files;
    - the commit: subject `PROJ-3 10003: Expire cached pages`, body lines, only `src/cache.rs` committed, an unrelated untracked file left alone, parent = the start commit; `tasks.commit_sha`, `verified.commit`, the event, and `commit-1.json` agree; the event comes before the test run; message unit test (summary on one line, cited IDs once each in order);
    - an agent's own commit is folded into one factory commit; an amend stops with `history-rewritten`; a no-change session is retried, three escalate `STUCK-RETRY-LIMIT`;
    - repeat safety: the node rerun and a lost `commit-1.json` give the same SHA and no new commit; `commit_task` on its own (a plan file never created is fine);
    - tiers: implement 1 and 2 on `cheap` (`claude-haiku-5-5`), the re-plan attempt 3 on `moderate` (`claude-sonnet-5-5`); three commits each starting with the Jira key; `tasks.commit_sha` = the last; each record holds its own commit;
    - without `commit_tasks` nothing is committed; the bundle holds the approved plan and the critic's findings and no research note, questions, or revision; the commit sink is idempotent and refuses an unknown task.
  - `uv run pytest` → `1683 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before this task).
  - `uv run --env-file .env pytest tests/integration/test_tracing.py` → `24 passed` (the Langfuse export test included).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `80 files already formatted`; `uv run mypy src/` → `Success: no issues found in 73 source files`; strict mypy on the new and changed test files → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 7 of 7 caught, each file restored byte for byte: out-of-plan check off (3 failed); subject without the Jira key (4); agent commits not folded (1); commit sink writes nothing (6); record ignores the commit (4); no-change session accepted (2); re-plan tier ignored (1).
- Issues found:
  - The opt-in Langfuse tracing test had been failing since E3-S3-T1 (`assert 22 == 20`); fixed here. It runs only when the three `LANGFUSE_*` variables are set, so the default suite never showed it.
  - The guards allow `git commit` and `git reset --soft`, so an implementer could amend the previous task's commit. The commit step now detects that and stops the task.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S5-T1):
  - The real factory wiring (E4) must pass `commit_tasks=True` and `on_commit=database_commit_sink(sf)` to each task's `RpiContext`, next to `lock_check` in `stop_checks`; the smoke harness shows how.
  - Each task's commit is on the story branch with subject `<jira-key> <task-id>: <summary>`; `tasks.commit_sha` holds the latest attempt's commit.
  - Wire `implement_tools()`/`implement_policy()` (with the researcher's, planner's, and critic's) into the real builder executor when it is built; it is still a stub. The fix session (E3-S5-T2) can reuse `implement_policy`, `out_of_plan`, and `commit_task`.

---

## 2026-11-17 · E3-S4-T3 · Critic session and critique gate · Done

- Commit: see the "E3-S4-T3: Critic session and critique gate" commit
- Files changed:
  - New: src/factory/rpi/critique.py, src/factory/agents/prompts/critic.md, tests/unit/test_critique_gate.py, docs/decisions/0066-critic-session.md.
  - Changed:
    - src/factory/rpi/nodes.py: the critique node passes `write_violation(Role.CRITIC, ...)` to `checked(..., written=)` and runs `check_critique` instead of a bare `CritiqueVerdict.model_validate`; an invalid verdict is a `retry` of the critique step; docstring rule.
    - docs/build-plan.md (subtasks ticked; the `run_critique` subtask reworded, decision 0066 item 2), CLAUDE.md (layout line).
- Design (decision 0066; all Claude's, "flag if wrong"):
  - No separate `run_critique`, as with `run_research`/`run_plan`: the chain's critique node already runs, saves, reuses, traces, costs, and retries the session, applies the gate, and writes `plan_reviews` through `on_verdict`.
  - Read only, the same three layers as the researcher and planner. A critic that changed a file stops with `STUCK-POLICY`, no retry, no `plan_reviews` row.
  - Citations: each finding's `cites` is any spec-index ID or an engineering rule `<file>#<heading>` from `bundles.engineering_rules` (heading normalized). Design sections, `plan-structure`/`owner`/`test-run`, and free text are refused; the prompt says to cite the AC or BR a design section serves.
  - Invalid verdict (off-schema, a `block` with a code outside the four allowed or no reason, an uncited finding): no `plan_reviews` row, not counted as a revise, critique rerun in a fresh session with the same bundle (problems not added, so the bundle stays as §7.5 defines it); the `attempts_per_check`-th gives `STUCK-RETRY-LIMIT`.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_critique_gate.py` → `36 passed`. Covers:
    - the prompt's rules (the four block codes and no others, cite, never suggest code, as data, no planner inputs); its `output.*` keys equal the `CritiqueVerdict` fields; LF endings;
    - a pass on `strong` (`claude-opus-5-5`) with schema `CritiqueVerdict`; the tier follows `factory.yaml`;
    - each verdict through the chain with a real `plan_reviews` table (SQLite, `database_verdict_sink`): `pass` (with rule-citing findings reaching the implement bundle), `revise` (findings in the next plan bundle; rows for rounds 1 and 2), the third revise → `STUCK-RETRY-LIMIT` with 3 rows, `block` for each of the four codes → escalated with that code and one row;
    - verdict checks: any spec ID and a configured rule accepted (heading whitespace normalized); unknown ID, design section, unknown rule, `plan-structure`, free text refused, each listed; 11 invalid verdicts (block with `STUCK-RETRY-LIMIT`/`STUCK-LIMIT`/`STUCK-PERMISSION`/no code/no reason, revise without findings, stop code on pass, unknown verdict, extra key, empty cite) refused;
    - in the chain: an invalid block and an uncited finding each rerun the critique fresh with an identical bundle and write no row; three invalid verdicts → `STUCK-RETRY-LIMIT`, no rows;
    - fresh session: the critique bundle holds the plan, the rules' exact text, the spec, the test log, and none of `research_note`/`questions`/`note_problems`/`revision`/`approved_plan`/`critic_findings`; with the real record sink and handoff lookup, the task's own research and planner records (saved: 6 rows) and the first verdict never reach a critic bundle;
    - read only: tools and policy; a write the runner reports and one only git sees each stop with `STUCK-POLICY` and no row; a `secrets` block beats a write;
    - a critic question pauses the task with its code and no row;
    - handoff records `<run>/<story>/<task>/critic/1` and `/2` with the summary.
  - `uv run pytest` → `1654 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before this task).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → all formatted; `uv run mypy src/` → `Success: no issues found in 72 source files`; strict mypy on the new test file → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 4 of 4 caught (critic write check off: 2 failed; citation check off: 2 failed; engineering-rule cites dropped: 3 failed; research note added to the critique bundle: 2 failed), each file restored.
- Issues found: none in the factory. A patch script missed `nodes.py` because the working copy has CRLF endings (`core.autocrlf=true`, index LF); it changed nothing, and the edits were made with the Edit tool. `git diff` shows only the intended lines.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S4-T4):
  - The implement bundle already holds the approved plan and the critic's findings (`BundleBuilder.implement`; findings from the passing verdict's record, `state["critique"]`).
  - Wire `critique_tools()`/`critique_policy()` (with the researcher's and planner's) into the real builder executor when it is built; it is still a stub.
  - Still open from E3-S3-T1: add `lock_check` to each task's `stop_checks` in the real factory wiring.

---

## 2026-11-17 · E3-S4-T2 · Planner session · Done

- Commit: see the "E3-S4-T2: Planner session" commit
- Files changed:
  - New: src/factory/rpi/plan.py, src/factory/agents/prompts/planner.md, tests/unit/test_plan_session.py, docs/decisions/0065-planner-session.md.
  - Changed:
    - src/factory/rpi/nodes.py: `check_plan_structure` moved to `rpi.plan` (still exported); the plan node passes `write_violation(Role.PLANNER, ...)` to `checked(..., written=)`; `plan_structure_check` runs `check_plan` (schema, then structure); docstring rule.
    - docs/build-plan.md (subtasks ticked; the `run_plan` subtask reworded, decision 0065 item 2), CLAUDE.md (layout line).
- Design (decision 0065; all Claude's, "flag if wrong"):
  - No separate `run_plan`, as with `run_research`: the chain's plan node already runs, saves, reuses, traces, costs, and retries the session, and its bundle already carries the feedback (`revision`: previous plan plus critic, structure, owner, or test-run findings) and the latest test log.
  - Read only, the researcher's three layers: read-only file tools plus the spec tools, `plan_policy` with nothing editable, and any changed file → `STUCK-POLICY`, no retry.
  - New plan rule: a plan file under the test paths is refused even when the task lists it (tests are locked first, decision 0063). Off-schema output is refused too (a second line; both runners already drop it). Either is a `revise` with `cites: plan-structure` and never reaches the critic.
  - The prompt tells the planner to find the engineering rules with the spec tools, since §7.5 gives them only to the critic's bundle. Changing the bundle would be a brief change, so it is left as it is.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_plan_session.py` → `29 passed`. Covers:
    - the prompt's rules; its `output.*` keys equal the `ImplementationPlan` fields, and the step keys equal `PlanStep`'s;
    - a valid plan accepted on `moderate` (`claude-sonnet-5-5`) with schema `ImplementationPlan`, reaching the critique and implement bundles unchanged; the tier follows `factory.yaml`;
    - the plan bundle: research IDs and sections as exact text, the baseline test log, questions, nothing from later steps;
    - feedback: the critic's `revise` findings and the previous plan in the next plan bundle; the owner's `revise` text likewise; a re-plan after a repeated failure gets the `attempt-2` log and a `test-run` finding;
    - plan checks: a step with no cited IDs, off-schema output, and missing output refused; a test-file plan refused (and allowed under other test paths); every problem listed; through the chain, a test-file plan and an off-schema plan are each revised without the critic;
    - read only: tools and policy; a write the runner reports, and one only git sees, each stop with `STUCK-POLICY` and no critic; ignored files do not count; a `secrets` block beats a write;
    - a planner question pauses the task with its code; an answered question reaches the plan bundle;
    - the handoff record `<run>/<story>/<task>/planner/1` keeps the summary and decisions.
  - `uv run pytest` → `1618 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before this task).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `76 files already formatted`; `uv run mypy src/` → `Success: no issues found in 71 source files`; strict mypy on the new test file → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 4 of 4 caught (planner write check off; test-file rule off; test paths emptied in the node; revision findings dropped from the bundle), each file restored byte for byte.
- Issues found: none in the factory. A question in one test was invalid (`STUCK-CONFLICT` needs two IDs); the test was fixed.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S4-T3):
  - The critic is read-only too (§7.6): pass `written=write_violation(Role.CRITIC, self.changed_files(record, result))` to `checked` in the critique node, as the research and plan nodes do.
  - The critique bundle already holds the plan and the engineering rules (`BundleBuilder.critique`); the verdict goes to `plan_reviews` through `on_verdict`.
  - Wire `plan_tools()`/`plan_policy()` (and the researcher's and critic's) into the real builder executor when it is built; it is still a stub.
  - Still open from E3-S3-T1: add `lock_check` to each task's `stop_checks` in the real factory wiring.

---

## 2026-11-17 · E3-S4-T1 · Researcher session · Done

- Commit: see the "E3-S4-T1: Researcher session" commit
- Files changed:
  - New: src/factory/rpi/research.py, src/factory/agents/prompts/researcher.md, tests/unit/test_research_session.py, docs/decisions/0064-researcher-session.md.
  - Changed:
    - src/factory/rpi/nodes.py: `check_research_note` moved to `rpi.research` (still exported); the research node uses `check_research` and passes `write_violation(...)` to `checked(..., written=)`; `after_session` takes `written`; new `changed_files(record, result)`; docstring rule.
    - docs/build-plan.md (subtasks ticked; the `run_research` subtask reworded, decision 0064 item 2), CLAUDE.md (layout line).
- Design (decision 0064; all Claude's, "flag if wrong"):
  - No separate `run_research`: the chain's research node (decision 0034) already runs, saves, reuses, traces, costs, and retries the session. `research.py` holds the researcher's own parts: read-only tools, guard policy, the note check, and the write check.
  - Read only in three layers: tools `read_file`/`list_directory`/`glob`/`grep` plus the spec MCP tools; `research_policy` with nothing editable; and after the session, any changed file (git's diff when snapshotted, plus the runner's `files_changed`) stops the task with `STUCK-POLICY`, not a retry (as decision 0062 did for the test reviewer). Git-ignored files do not count.
  - Stop order: SAFETY still wins; otherwise a write comes before a raised question or another guard block.
  - The tier is whatever `factory.yaml` gives `researcher` (`moderate` in the template).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_research_session.py` → `34 passed`. Covers:
    - the prompt's rules, and that its `output.*` keys equal the `ResearchNote` fields;
    - a valid note accepted on `moderate` (`claude-sonnet-5-5`) with schema `ResearchNote`, reaching the plan bundle with exact text; the tier follows `factory.yaml`;
    - unknown ID, unknown section or file, a missing path, `..`, absolute, drive-letter, and backslash paths all refused; off-schema and missing output refused; every problem listed;
    - an unknown ID is retried with `previous_note_problems`; a path outside the repo is retried until `attempts_per_check`, then `STUCK-RETRY-LIMIT`, with one record per try;
    - read-only tools and policy; writes the runner reports, writes only git sees, and a commit each give `STUCK-POLICY` with no retry; ignored files do not count; a write beats a question; a `secrets` block beats a write;
    - a raised question pauses the task with its code and `question_id`; an answered question reaches the next research bundle;
    - the session's handoff record `<run>/<story>/<task>/researcher/1` is saved with the agent's summary.
  - `uv run pytest` → `1589 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests; the one warning was there before this task).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `74 files already formatted`; `uv run mypy src/` → `Success: no issues found in 70 source files`; strict mypy on the new test file → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 6 of 6 caught (write check off; runner's list ignored; git diff ignored; question before write; note check skipped; task-file shortcut removed), each file restored byte for byte.
- Issues found: none in the factory. One test first reused the previous chain's saved session in the same run folder; it was split into two tests.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S4-T2):
  - The planner is read-only too (§7.6): pass `written=write_violation(Role.PLANNER, self.changed_files(record, result))` to `checked` in the plan node, as the research node does.
  - Wire `research_tools()` and `research_policy()` (and the planner's equivalents) into the real builder executor when it is built; it is still a stub.
  - Still open from E3-S3-T1: add `lock_check` to each task's `stop_checks` in the real factory wiring.

---

## 2026-11-17 · E3-S3-T1 · Lock tests after reviewer approval; smoke-pack FT-10 · Done

- Commit: see the "E3-S3-T1: Lock tests after reviewer approval; smoke-pack FT-10" commit
- Owner decisions (asked this session; the recommended option chosen both times), recorded in decision 0063:
  - The lock is held by the factory: `runs/<run>/tests/<story>/lock.json` plus the story state. No sentinel file in the worktree.
  - FT-10 follows the pack's `factory-tests/FT-10.md` (run clock limit), as decision 0058 did for FT-02/03/08/09. The plan's locked-tests scenario is still tested, but not under the name FT-10. Plan change: the E3-S3-T1 entry in docs/build-plan.md is rewritten.
- Files changed:
  - New: src/factory/checks/test_lock.py, tests/unit/test_lock_tests_node.py, tests/fault_injection/test_ft10.py, docs/decisions/0063-test-lock.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_review_tests_node` locks by default (`lock_tests=` still overrides and may return the lock file); the story state gets `tests_lock` and `tests_status: locked`.
    - src/factory/graph/state.py: `TestsStatusValue` adds `locked`; `StoryState.tests_lock`.
    - src/factory/checks/limits.py: stop-reason durations under one minute are shown in seconds.
    - tests/integration/test_e2e_smoke.py: the smoke run runs the full stage 4 (writer, reviewer, lock) and `lock_check`; `SmokeFactory.make_runner` and `SmokeFactory.now`; a new test for an implementer touching locked tests.
    - tests/integration/test_tracing.py, tests/fault_injection/test_ft09.py: the two extra stage-4 sessions.
    - tests/unit/test_limits.py, docs/build-plan.md, CLAUDE.md (layout line).
  - `hooks/guard_edit.py` is unchanged: it already blocks locked test paths when the policy says so (decision 0032).
- Design (decision 0063; items 1–8 are Claude's, "flag if wrong"):
  - `lock_story_tests` records `HEAD`, the test paths, and the SHA-256 of each test file. It refuses uncommitted test files and stories with no test files. It keeps an existing lock and never re-locks. It writes one `tests_locked` event.
  - `lock_check` is a `StopCheck`, so it runs before every RPI step. It gives `STUCK-POLICY` when a test file was added, changed, or removed since the lock, and also when there is **no lock at all**, so stage 5 never runs on unapproved tests.
  - `story_policy(config, role, *, run_id, story_key, plan_files=)`: before the lock only the test writer may edit tests; after it, nobody may.
  - FT-10 runs on a fake clock that moves one second per session. SMOKE-3 stops with `STUCK-LIMIT` before its plan-structure check (4.0 s against 3.6 s). The diagnosis session counts as working time, so the clock pauses at 5 s.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_lock_tests_node.py` → `23 passed`. Covers:
    - the node locks approved tests (file, state, event, commit = the writer's commit), is repeat-safe, does not re-lock, and never locks an escalated story;
    - uncommitted files (changed, untracked, staged, deleted) are refused;
    - `lock_changes`/`lock_check` find changes, additions, deletions, a new `conftest.py`, and committed changes, ignore source-only changes, and stop a story with no lock;
    - policies per role before and after the lock;
    - the real `hooks/guard_edit.py` allows the writer's edit before the lock and blocks a file-editor edit and a shell redirect into `tests/` after it (exit 2, rule `tests-locked`), for the writer and the implementer; the SDK hook event becomes a guard block, a `STUCK-POLICY` stop, and a `guard_blocked` event row.
  - Done-when: `uv run pytest tests/fault_injection/test_ft10.py` → `1 passed`. `STUCK-LIMIT`; the issue's raw error is `run working time 4.0 s reached run_hours (3.6 s); no new work starts`, with `elapsed_seconds`/`limit_seconds`; waiting for the owner adds no time; a rerun starts nothing and a fresh task's check stops at once; after the owner raises `run_hours` in both places and answers, SMOKE-3 resumes at the stopped step and the next pass builds SMOKE-4.
  - `uv run pytest tests/integration/test_e2e_smoke.py` → `13 passed, 1 skipped`. Includes the new test: an implementer edit to a locked test stops at `test_run` before the tests run; a reported tests-locked guard block stops at `implement`; SMOKE-4 never starts.
  - Full suite: `uv run pytest` → `1555 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `72 files already formatted`; `uv run mypy src/` → `Success: no issues found in 69 source files`; strict mypy on the new and changed test files → `Success`.
  - `uv run --env-file .env factory check` → `READY`; smoke-pack `factory check` → `READY`.
  - Mutation checks: 11 of 11 caught, each file restored byte for byte: changed files not reported; no lock passes the check; uncommitted tests locked; lock rewritten every run; policy ignores the lock; other roles unlocked before the lock; untracked test files ignored; node skips the default lock; state not updated; durations back to minutes; smoke run without the lock check.
- Issues found:
  - The run-clock reason printed `0.1 min reached run_hours (0.1 min)` for FT-10, which states neither value. It is fixed (seconds under a minute), as decision 0058 did for USD.
  - The plan's sentinel design would have put the lock where agents can edit it (owner chose the factory-held lock).
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S4-T1):
  - Add `lock_check(config, run_id, story, worktree)` to each task's `RpiContext.stop_checks` wherever the real factory wires the RPI chain; the smoke harness shows how.
  - The real builder executor (still a stub) should write `story_policy(...)` to `/bundle/guard-policy.json` before each session.
  - The smoke run now has 12 sessions and records; the oldest 10 records are trimmed, and each task's bundles carry the two story-level stage-4 records.
  - Not done here (decision 0063): resuming a task stopped by the lock check needs a person to restore the test file first.

---

## 2026-11-17 · E3-S2-T2 · Owner answer: every raise_question goes to a person · Done

- Commit: see the "E3-S2-T2: record the owner's answer on who answers questions" commit
- Files changed: docs/decisions/0062-test-reviewer-session.md ("Owner answer" section).
- Answer: no agent answers `raise_question`, including the research agent. Every question, from any session and any stage (the test writer and test reviewer included), escalates to a person as `STUCK-MISSING-INFO`. No code change; the factory already works this way.
- Checks: documentation only; no code or test changed.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S3-T1): when stage-4 questions are imported (decision 0062, "Not done here"), they become open escalations for a person, never answered by an agent.

---

## 2026-11-17 · E3-S2-T2 · Test reviewer session · Done

- Commit: see the "E3-S2-T2: Test reviewer session" commit
- Files changed:
  - New: src/factory/agents/test_reviewer.py, src/factory/agents/prompts/test_reviewer.md, tests/unit/test_review_tests_node.py, docs/decisions/0062-test-reviewer-session.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_review_tests_node(...)`, the full stage-4 node; `_StoryTestsSetup` shared with `make_write_tests_node` (behaviour unchanged).
    - src/factory/graph/state.py: `StoryState.tests_status` and `tests_review`.
    - src/factory/checks/watchdog.py: `test_reviewer_session_started` is not progress.
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0062, all "flag if wrong"):
  - Verdict `TestReview` = `approve` or `reject` with findings; each finding cites exactly one story AC/BR ID, required tag, or test file. Anything else is an invalid verdict, retried in a fresh session up to `attempts_per_check`, then `STUCK-RETRY-LIMIT`.
  - Fresh session: the bundle is the writer's bundle without `revision`, plus the full text of every story test file. Nothing from the writer's session (chat, notes, bundle) or an earlier review.
  - Strong tier, `TestReview` schema, read-only. A changed worktree stops the chain with `STUCK-POLICY`; a guard block (reviewer or writer) with `STUCK-SAFETY`/`STUCK-POLICY`.
  - A writer round failing its code checks is a rejection and skips the reviewer. Approve → `lock_tests(story, worktree)` seam. Reject → writer again with the findings, at most once (`MAX_REWRITES` = 1). The second rejection escalates `STUCK-RETRY-LIMIT`.
  - Escalation is story-level: one row (task `NULL`), ID `tests_escalation_id(run, story)`, story row and state `escalated`, `tests_escalated` event once, `on_escalation` on every run.
  - Repeat-safe through `review-<n>.json` and `verdict-<n>.json` in `story_tests_dir`.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_review_tests_node.py` → `18 passed`, all with `FakeAgentRunner`. Covers: approve routes to the lock (strong tier, schema, record with no commit, strong cost row, events); the reviewer bundle has exactly the listed keys and nothing from the writer's notes or earlier review; reject routes to a second writer round with the findings in `revision`; a failed code check is a rejection that skips the reviewer; two rejects escalate (row, story row, state, one event, rerun adds nothing, skipped once escalated); invalid verdicts retried, then escalated; a reviewer edit escalates `STUCK-POLICY`; guard blocks (`secrets` → SAFETY, `edit` → POLICY; writer's too); rerun starts no session and writes no file, commit, record, cost, or event; a crash while saving the reviewer's record is finished by the rerun; the stage graph runs import then the chain to `close`.
  - `uv run pytest tests/unit/test_review_tests_node.py tests/unit/test_write_tests_node.py` → `36 passed in 39.23s`.
  - Full suite: `uv run pytest` → `1528 passed, 20 skipped` (the skips are the opt-in PostgreSQL, Langfuse, and image tests).
  - `uv run ruff check src/` → `All checks passed!`; `uv run ruff format --check src/` → `72 files already formatted`; `uv run mypy src/` → `Success: no issues found in 68 source files`; strict mypy on the new test file → `Success`.
  - Mutation checks: 16 of 16 caught, each file restored byte for byte: rewrite limit 2; no findings to the writer; writer notes in the bundle; cites not checked; reviewer edits allowed; guard blocks ignored; invalid not retried; saved verdict not reused; saved session not reused; wrong role/tier; no schema; writer guard ignored; lock on escalation; story row not escalated; escalation event every run; start event counted as progress.
- Issues found: my Edit-tool and script edits on Windows briefly left CRLF in the changed files; converted to LF and checked with Python (0 CRLF pairs) before committing.
- Open questions: none new. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S3-T1):
  - Plug the lock into `make_review_tests_node(..., lock_tests=)`. It is called with `(story_key, worktree)` on every run of the node for an approved story, so it must be repeat-safe.
  - `StoryState.tests_status == "approved"` marks a story ready to lock. The node does not change the story's status.
  - The smoke run's stage 4 still passes through; wire the full node (writer, reviewer, lock) into `SmokeFactory` once the lock exists, which changes the smoke counts once.
  - Not done here (decision 0062): importing stage-4 `raise_question` files, and resuming a story escalated at stage 4.

---

## 2026-11-17 · E3-S2-T1 · Owner answer: tests only under the test paths · Done

- Commit: see the "E3-S2-T1: record the owner's answer on in-source tests" commit
- Files changed: src/factory/agents/prompts/test_writer.md (step 4), docs/decisions/0061-test-writer-session.md ("Owner answer" section).
- Answer: option A. The test writer writes only under the test paths. A pack whose test plan lists unit tests per source file (the real pack's Rust `#[cfg(test)]` style) gets them as test files under `tests/`, against the public interface. In-source test modules are not allowed, because the test lock works on whole paths. No guard or lock change.
- Checks: `uv run pytest tests/unit/test_write_tests_node.py` → `18 passed in 15.54s` (the prompt change does not affect the tests).
- Open questions: the E3-S2-T1 question on in-source tests is closed. Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S2-T2): the reviewer's prompt should accept public-API unit tests under `tests/` as meeting a test plan that lists unit tests per source file.

---

## 2026-11-16 · E3-S2-T1 · Test writer session · Done

- Commit: 129cb01 ("E3-S2-T1: Test writer session")
- Files changed:
  - New: src/factory/agents/test_writer.py, src/factory/agents/prompts/test_writer.md, tests/unit/test_write_tests_node.py, docs/decisions/0061-test-writer-session.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_write_tests_node(...)`, the stage-4 node.
    - src/factory/graph/state.py: `StoryState.test_files` and `tests_result`.
    - src/factory/graph/worktree.py: `commit_paths` and `last_commit_of`.
    - src/factory/spec/bundles.py: public `BundleBuilder.design_sections(files, ids)` and `quote_entry`.
    - src/factory/agents/guard_checks.py: public `matches_entries`.
    - src/factory/config.py: `story_tests_dir(run, story)`.
    - src/factory/checks/watchdog.py: `test_writer_session_started` is not progress.
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0061, all "flag if wrong"):
  - The pack's test plan is the single `build-input/NN-test-plan.md`. The build plan's `12-test-plan.md` is read as "the pack's test plan": the smoke pack has `05-test-plan.md` and the real pack `08-test-plan.md`.
  - The story's required tests are one plain `@AC-xxx` per AC of its tasks, then every task slice tag. IDs the pack lacks (drift) are left out; the rest of the story is still written.
  - Bundle `bundles_dir/<story>.write_tests.json`: the story, its tasks, `required_tests` (`tag`, `name_contains` = `filter_name`), the AC text then the cited BR text, the whole test plan, the design sections, and `test_paths`.
  - The session runs as `Role.TEST_WRITER` on the story key, moderate tier, with no output schema. The files are the output.
  - Code checks a round:
    - the session ended `done`;
    - only test paths changed, and at least one test file;
    - every required tag, and its name filter, appears in the story's test files.
  - A failed round is reported (`tests_check_failed`), not escalated. Routing it is E3-S2-T2's job.
  - After a `done` session the orchestrator commits only the test-path files on the story branch, and that commit is `verified.commit`. A failed session commits nothing.
  - Repeat-safe: `runs/<run>/tests/<story>/write-<n>.json` (the session) and `result-<n>.json`. A saved result is returned as is; a saved session is reused, and the commit, record, and cost are each written once.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_write_tests_node.py` → `18 passed in 15.77s`, all with `FakeAgentRunner`. The tests cover:
    - the node returns `test_files == ["tests/test_tempconv.py"]` and `tests_result`;
    - the file is committed alone on `story/SMOKE-2-…`, and the worktree is clean;
    - the bundle holds AC-001..004 and BR-01..03 as exact index text, `05-test-plan.md` whole, design sections, `required_tests`, and nothing from `holdout/`;
    - the record `<run>/SMOKE-2/-/test_writer/1` has `verified.commit` = the commit, and the cost row is on the moderate tier;
    - a rerun starts no session and adds no commit, record, cost, or event, and the result bytes are identical;
    - a crash while saving the record is finished by the rerun with one commit;
    - a missing tag and a misnamed test (`ac_003_`) are reported; a file under `src/` is reported and not committed; a failed session commits nothing;
    - `escalated` and `done` stories are skipped;
    - a drifted SMOKE-4 (BR-09) still needs `@AC-004`;
    - slice tags: `@AC-017:unit_io` does not satisfy `@AC-017:unit`, and `ac_017__api_` does not satisfy `ac_017__api__`;
    - the pack must hold exactly one test plan;
    - the stage graph runs import, then the writer, to `close`.
  - Mutation checks: 14 of 14 caught, each file restored byte for byte. The mutants:
    - the saved result is not reused
    - the saved session is not reused
    - a failed session is committed
    - non-test files are committed
    - the slice tag has no end check
    - the name filter is not checked
    - outside paths are not reported
    - the record has no commit
    - an unknown BR is kept
    - slices are not required
    - two test plans are accepted
    - an escalated story is written
    - the start event counts as progress
    - no check-failed event
  - `uv run --env-file .env pytest` → `1521 passed, 9 skipped, 1 warning in 239.53s`. That is up 18 from 1503. The skips are the builder-image tests; the warning is the SDK's pydantic notice.
  - `uv run mypy src/` → no issues in 67 files. `mypy --strict tests/unit/test_write_tests_node.py` passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks (152 files).
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
  - No committed file contains a CR.
- Issues found:
  - The stage-3 plan commit is the story branch's first commit, because worktrees start from `main` after import.
  - This repo's pytest collects any function named `test*` in a test module, so test helpers must not start with `test`.
- Open questions:
  - New: the real pack's test plan puts unit tests in `src/*.rs` (Rust `#[cfg(test)]`). The test writer may write only under the test paths (§7.6, §7.7), so those tests would have to be integration tests under `tests/` against the crate's public API. Should in-source unit test modules be allowed for the test writer (a guard and lock change), or is `tests/` only correct? This needs answering before the real pack's stage 4.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S2-T2):
  - The writer is `write_story_tests(spec, ..., attempt=n, findings=[{"cites", "text"}])`. Round n+1 reads the earlier rounds' files from the worktree, and its bundle gets `revision.findings`. `read_story_tests(config, run, story, attempt)` gives a round's `StoryTests` (`status`, `files`, `commit`, `problems`).
  - A code-check failure (`status: failed`) should count as a rejection, like the reviewer's, for the "max 1 rewrite round, then escalate" rule.
  - The reviewer is read-only. Give it the committed test files, the same story spec, and the writer's record (story-level `get_records(story_id, None, ...)`).
  - Wire stage 4 (writer, reviewer, and E3-S3's lock) into `SmokeFactory.tests` once it is complete. That changes the smoke and fault tests' session, cost, and record counts, and SMOKE-3's bundles then carry the story-level records. Not done here, so the counts change once.

---

## 2026-11-16 · E3-S1-T1 · Import the Jira plan into the run · Done

- Commit: 2d64f45 ("E3-S1-T1: Import the Jira plan into the run")
- Files changed:
  - New: src/factory/jira/importer.py, tests/unit/test_import_plan_node.py, docs/decisions/0060-jira-plan-import.md.
  - Changed:
    - src/factory/graph/nodes.py: `make_import_plan_node(...)`, the event names, and `StageUpdate` with optional `status`/`stories`/`tasks`/`escalations`.
    - tests/integration/test_e2e_smoke.py: `SmokeFactory.jira_import` now calls the real node (its hand-written import and `_task_row` are gone).
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line).
- Design (decision 0060, all "flag if wrong"):
  - `import_plan(recording_dir, index, config) -> RunPlan`: load (E0-S7-T1) plus `check_plan` (E0-S7-T2). A failure raises `PlanImportError`; the node then ends the run `failed`, writes a `jira_plan_import_failed` event, and writes nothing else.
  - The Jira file hash is the SHA-256 over every file in the recording folder, by relative path. It is in `plan.json` and `runs.jira_file_hash`.
  - `runs/<run>/plan/plan.json` (`factory-run-plan/1`): with the same hash it is reused without loading the recording again. A different hash raises `JiraPlanChangedError`, so the run stays resumable. The run row's hash catches a deleted `plan.json`.
  - `plan/plan.md` is committed alone in the app clone on `app_default_branch`, before any story worktree exists. Nothing is pushed.
  - Rows: stories `ready`, tasks `pending`, or `escalated` when drifted. Existing rows keep their status. The node's state is read from the rows.
  - Drift: one open escalation row per drifted task (story and task set, `ids` = the IDs the pack lacks) and one per uncovered AC (no story or task). ID = `uuid5(ESCALATION_NAMESPACE, "<run>/jira_import/<subject>")`, so it cannot collide with a chain's numbered IDs. A `drift_escalated` event is written once per row. `on_escalation(EscalationRequest)` is called after the commit on every run (repeat-safe seam).
  - To Do for every story and task through `JiraProgress.imported` (`track_jira=True` by default).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_import_plan_node.py` → `17 passed in 8.98s`. The tests cover:
    - `plan.json` is written at `<workspace_root>/runs/<run-id>/plan/plan.json` with LF line ends.
    - `plan/plan.md` is committed alone in the app clone. The working tree is clean and the branch is `main`. Jira text with `|` and newlines stays inside its cell.
    - The rows carry `jira_key`, `risk`, layer, files, test IDs, linked IDs, dependencies, and checklist items.
    - SMOKE-4 citing an unknown `BR-09` gives one escalation, for SMOKE-4 only, and SMOKE-3 stays `pending`. A new `AC-005` gives one escalation with no story or task. Both together give two.
    - A rerun gives the same state, identical `plan.json` and `changes.jsonl` bytes, the same app HEAD, and the same row counts (1, 2, 1), and does not reload the recording.
    - A crash after `plan.json` is finished by the rerun.
    - A changed recording raises `JiraPlanChangedError`, also after `plan.json` is deleted.
    - A plan failing a check ends the run `failed`.
    - The stage graph runs the node to `close`, and stops at `jira_import` on a broken recording.
  - Mutation checks: 13 of 13 caught, each file restored byte for byte. The mutants:
    - a drifted task starts `pending`
    - no `plan.json` hash check
    - no run-row hash check
    - escalation written twice
    - the AC escalation names a task
    - a rerun resets the status
    - the plan is not rendered
    - the hash ignores paths (caught after I changed the rename test to keep the file order)
    - the checks are ignored
    - a rerun reloads the recording
    - no To Do at import
    - the drift event is written on every run
    - pipes are not escaped
  - The smoke, Jira-tracking, and fault tests run the real node: `uv run pytest tests/integration/test_e2e_smoke.py tests/integration/test_jira_tracking_smoke.py tests/fault_injection` → `21 passed, 1 skipped` (the skip is the PostgreSQL opt-in).
  - Real pack, read-only: `import_plan` gives 4 epics, 10 stories, 21 tasks, and 0 findings, matching decision 0022. `plan.md` has 21 task rows.
  - `uv run --env-file .env pytest` → `1503 passed, 9 skipped, 1 warning in 212.13s`. That is up 17 from 1486. The skips are the builder-image tests; the warning is the SDK's pydantic notice.
  - `uv run mypy src/` → no issues in 66 files. `mypy --strict` passes on the new test file and, with `MYPYPATH`, on the smoke, tracker, and fault tests. `ruff check` and `ruff format --check` pass on src, tests, and hooks (149 files).
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Issues found:
  - Removing AC-004 from a pack copy breaks the spec index, because other documents cite it. So the task-drift test adds an unknown BR to the recording copy instead.
  - The smoke fixture's JSON is checked out with CRLF on Windows. The test edits it through `json`, not text.
- Open questions:
  - New: none beyond the "flag if wrong" items in decision 0060.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S2-T1):
  - The stage-3 node is `make_import_plan_node(config, session_factory, index=, on_escalation=, on_event=, track_jira=)`. The real run wiring must:
    - pass `on_escalation`, so drift escalations get a GitHub issue and a notification;
    - pass `on_event` (a `database_event_sink` with `observer=JiraProgress.for_run(...)`);
    - never start a task whose state is `escalated`.
  - The stories and tasks come from the run state, or from `read_run_plan(config, run_id)`, which gives the full `JiraPlan`. Stage 4 should read the plan from there, not from the recording.
  - How an owner's answer releases a drift-escalated task or AC is not built. `resume_task` needs an RPI chain, and a drifted task has none.
  - The app clone's `main` gains one local commit per run (`plan/plan.md`). Pushing it is the PR and merge work's job (E3-S7).

---

## 2026-11-16 · E2-S7-T1 · Jira status writer in file mode · Done

- Commit: 59fa5c7 ("E2-S7-T1: Jira status writer in file mode")
- Files changed:
  - New: src/factory/jira/tracker.py, tests/unit/test_jira_tracker.py, tests/integration/test_jira_tracking_smoke.py, docs/decisions/0059-jira-status-writer.md.
  - Changed:
    - src/factory/observability/events.py: `record_event(..., observer=)` and `database_event_sink(..., observer=)`. The observer gets each committed row as a `RecordedEvent` that carries the story's and task's Jira keys.
    - src/factory/rpi/nodes.py: the `rpi_task_*` end events also carry `plan_round`.
    - src/factory/jira/__init__.py: exports.
    - tests/integration/test_e2e_smoke.py: `SmokeFactory.track_jira` (off by default; writes `To Do` at import and passes the observer to the chain's sinks).
    - tests/unit/test_rpi_chain.py: one assertion on `plan_round`.
    - docs/build-plan.md (subtasks ticked; the Files line notes the hook's real place), CLAUDE.md (layout, plus a lesson).
  - Not changed: `src/factory/graph/nodes.py`. The plan named it for the event hook, but its stage nodes are still stubs that emit nothing. Every task state change already passes through `record_event`, so the hook is there (decision 0059).
- Design (decision 0059):
  - `JiraProgress` is the events observer. Each RPI step and test run gives In Progress, with a comment naming the step. A finished chain gives Done. Escalated, awaiting plan approval, and the owner's `block` give Blocked, and the comment links the issue: the live URL, or the dry-run file's workspace path.
  - A story follows its tasks: In Progress at the first task change, Blocked while any task is blocked, then back to In Progress. `story_pr_opened` gives In Review and `story_merged` gives Done; E3 emits these.
  - `imported(plan)` writes To Do for every story and task.
  - `FileJiraTracker` appends to `changes.jsonl` (with `fsync`) and rebuilds `status.json` from the whole log, atomically. It is repeat-safe by (issue, change id), where the change id comes from the change (`research-1`, `escalated-<id>`), not from the event row. It cuts off a torn last line. `LiveJiraTracker` raises `NotImplementedError`.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_jira_tracker.py tests/integration/test_jira_tracking_smoke.py` → `36 passed in 15.34s`.
    - Smoke run: `changes.jsonl` equals the expected 26 entries in order. That is 3 To Do, then SMOKE-3's 8 step changes and Done (with the story's change at its first step), then SMOKE-4's 6 and Done. `status.json` shows SMOKE-3 and SMOKE-4 `Done` and SMOKE-2 `In Progress`.
    - Rerunning the finished run leaves `changes.jsonl` byte-identical. A run killed mid-build and resumed gives the same 26 entries.
    - Escalation (FT-09's budget stop): SMOKE-3 and SMOKE-2 are `Blocked`, both linking `runs/<run>/github/issues/<escalation-id>.json`. A rerun adds nothing. After the answer and `resume_task`: SMOKE-3 `plan-1` In Progress, the story is "no longer blocked", and in the end both tasks are `Done`.
    - Unit: writing the same change twice records it once (also from a new tracker), and the live URL wins over the path.
  - Mutation checks: 9 of 9 caught, each file restored byte for byte. The mutants: no dedupe; dedupe by id only; the story never unblocks; the story ignores other blocked tasks; no issue link; the observer is not called; no `plan_round` on end events (caught after I added the chain assertion); the event-row ID used as the change id; test runs not tracked.
  - `uv run --env-file .env pytest` → `1486 passed, 9 skipped, 1 warning in 202.26s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 65 files. `mypy --strict` on the 3 new or changed smoke and tracker test files, and on `tests/fault_injection/` → no issues. `ruff check` and `ruff format --check` pass on src, tests, and hooks (147 files).
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- **E2 done criteria (§12.3)**, all run this session:
  - *Fake-agent tests cover every stop code and every critique verdict*: `uv run pytest tests/unit/test_stop_codes.py tests/unit/test_rpi_chain.py` → `124 passed in 9.51s`. `test_stop_codes.py` exercises all 7 codes (`MISSING-INFO`, `CONFLICT`, `RETRY-LIMIT`, `LIMIT`, `PERMISSION`, `POLICY`, `SAFETY`) and the critic's `pass`, `revise`, and `block` verdicts (`block` once per allowed code).
  - *The Jira status file reflects every task state change in a smoke run*: `tests/integration/test_jira_tracking_smoke.py` → `3 passed in 19.65s` (above).
  - *Smoke-pack FT-02, FT-03, FT-08, and FT-09 pass*: `uv run pytest tests/fault_injection` → `7 passed in 9.69s`.
- Decisions: 0059. All of it is "flag if wrong". The main points:
  - Each RPI step counts as its own state change.
  - To Do is written at import, once per run.
  - The owner's `block` maps to Blocked.
  - A task is Done when its chain ends; the story is Done when it merges.
  - A story returns to In Progress (not In Review) when its last blocked task resumes.
- Issues found:
  - My Python edits on Windows wrote CRLF into two files. The mutation script missed its target, which is how I found it. I normalised the files before committing. It was the second time (E2-S6-T1 too), so CLAUDE.md now has a lesson.
  - mypy found that `EventObserver` must accept a non-`None` return; it is now `Callable[[RecordedEvent], object]`.
- Open questions:
  - New: none beyond the "flag if wrong" items.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E3-S1-T1):
  - E2 is done.
  - The real stage-3 import must call `JiraProgress.for_run(config, run_id).imported(plan)`. Every event sink of the run must get `observer=JiraProgress.for_run(...)`, or Jira tracking stops. The smoke harness shows the wiring under `track_jira=True`.
  - E3's pull request and merge code should emit `story_pr_opened` (`data.pull_request`) and `story_merged` as story-level events (no task ID).
  - Still not built: nothing writes the `tasks`/`stories` status columns in the database.

## 2026-11-16 · E2-S6-T1 · Smoke-pack fault tests FT-02, FT-03, FT-08, FT-09 · Done

- Commit: edbec28 ("E2-S6-T1: smoke-pack fault tests FT-02, FT-03, FT-08, FT-09")
- Files changed:
  - New: tests/fault_injection/conftest.py, tests/fault_injection/test_ft02.py, test_ft03.py, test_ft08.py, test_ft09.py, docs/decisions/0058-smoke-fault-tests.md.
  - Changed:
    - src/factory/checks/limits.py: `usd(value)` for the budget stop reasons (a 0.001 USD limit read `0.00 USD`).
    - tests/unit/test_limits.py: sub-cent reason test plus 7 `usd` cases.
    - tests/integration/test_e2e_smoke.py: `smoke_config(tmp_path, pack=, limits=)`; `SmokeFactory.run_task` split into `task_graph(...)` and a `context_extras(task, context, runner)` hook; `task_config(run, task)`. No behaviour change.
    - docs/build-plan.md (Plan change applied, subtasks ticked), CLAUDE.md (command and layout).
- Design (decision 0058): the tests follow the pack's FT definitions (owner's choice, Plan change entry below), each on a copy of the smoke pack.
  - FT-02 / FT-03: the document is deleted.
    - `check_pack` raises `ReadinessError`, and its first problem is `Missing required document: build-input/<file>`.
    - `factory check` exits 1, `NOT READY`, with the same first line.
    - The run stops at `readiness`: no tasks, sessions, test runs, worktree, `github/` folder, escalations, or costs.
  - FT-08: a `Blocks` link back from SMOKE-4 to SMOKE-3, on both issues.
    - `factory check` prints exactly `Dependency cycle: SMOKE-3 -> SMOKE-4 -> SMOKE-3`, and nothing is built.
    - With the link removed, it prints `READY` and a new run finishes both tasks.
  - FT-09: `task_budget_usd: 0.001` in the config and the policy (`READY`, not FT-06). SMOKE-3's research costs 0.0125 USD.
    - `STUCK-LIMIT` before `plan`.
    - One open escalation with a dry-run issue. Raw error: `task SMOKE-3 cost 0.0125 USD reached task_budget_usd (0.001 USD)`. Details hold the spend and the limit, `blocked_work` includes SMOKE-4, and the diagnosis is labelled.
    - A second pass starts nothing.
    - An answer on the open issue is only pending. After it is closed and the budget is set back to 2.00 in both places, `resume_task` continues at `plan` (planner, critic, planner, critic, implementer; no research). The next pass builds SMOKE-4.
    - Afterwards: the escalation is resolved, there is one decision, and SMOKE-4's bundle carries the answer.
- Checks:
  - Done-when: `uv run pytest tests/fault_injection/test_ft02.py tests/fault_injection/test_ft03.py tests/fault_injection/test_ft08.py tests/fault_injection/test_ft09.py` → `7 passed in 9.19s`.
  - Mutation checks: 8 of 8 caught, each restored byte-exact; `git status` showed only this task's files afterwards. The mutants:
    - missing document not reported (FT-02/03);
    - cycles ignored (FT-08);
    - FT-09: 2-decimal reason; task budget check off; resume reruns research; dependent task not held; an answer accepted on an open issue (first missed; I added the open-issue step); no `on_escalation`.
  - `uv run --env-file .env pytest` → `1450 passed, 9 skipped, 1 warning in 190.20s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 64 files. `mypy --strict tests/fault_injection/` (with `MYPYPATH="tests/integration;tests/fault_injection"`) → no issues in 5 files. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0058. Marked "flag if wrong": the harness reuses `SmokeFactory` through `sys.path`; FT-08's "until resolved" is shown with a new run after the fix; FT-09's "other tasks wait" covers only the dependent task; the `usd` formatting.
- Issues found:
  - The budget stop reasons rounded a 0.001 USD limit to `0.00 USD` (fixed).
  - My mutation script's first version wrote CRLF line endings back into restored files. I caught it with `git status`, restored the files from git, and the script now restores bytes exactly.
- Open questions:
  - New: none beyond the "flag if wrong" items.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S7-T1):
  - `tests/fault_injection/conftest.py` `FaultFactory` is a ready smoke run with escalations wired. FT-09's flow covers a task going escalated, answered, resumed, and done, which E2-S7's integration test needs to track.
  - Still not built: nothing writes `tasks`/`stories` status `escalated` in the database (the smoke `build` stage keeps it only in the run state); holding independent tasks during an escalation is the scheduler's (E3).

## 2026-11-16 · Plan change · E2-S6-T1 follows the pack's FT definitions

- What: E2-S6-T1's subtasks described different faults from the pack's `factory-tests/FT-02.md`, `FT-03.md`, `FT-08.md`, and `FT-09.md`. Brief §11.3 says to implement each FT from the pack. The owner chose the pack's definitions.
- Changed in docs/build-plan.md (E2-S6-T1):
  - goal, files (adds `conftest.py`), and done-when (the stop, the issue or its absence, and what happened to the rest of the work);
  - the four subtasks rewritten (missing BR doc, missing AC doc, `Blocks` cycle, task budget 0.001 with resume).
- Not changed: the coverage table rows (still FT-02, FT-03, FT-08, FT-09 → E2-S6-T1). The old scenarios stay covered elsewhere: retry limit, conflict, and run budget by E2-S1-T2's stop-code tests, and drift `STUCK-MISSING-INFO` by FT-05 (E3).
- Decision: docs/decisions/0058-smoke-fault-tests.md.

## 2026-11-16 · E2-S5-T1 · Record answer and resume story · Done

- Commit: 79b6402 ("E2-S5-T1: record the owner's answer and resume the task from its checkpoint")
- Files changed:
  - New: src/factory/escalation/resume.py, tests/unit/test_escalation_resume.py, src/factory/db/migrations/versions/0006_attempt_reset_and_decision_escalation.py, docs/decisions/0057-record-answer-and-resume.md.
  - Changed:
    - src/factory/db/models.py: `attempts.reset_by` (nullable FK to `escalations`, CASCADE as decision 0014 requires); `decisions.escalation_id` unique.
    - src/factory/checks/fingerprints.py: `attempt_count` skips reset rows; new `reset_attempts`.
    - src/factory/spec/bundles.py: `BundleSpec.decisions` and `append_decision`; the base bundle has `decisions` when there are some.
    - src/factory/rpi/nodes.py: `RpiContext.decision_lookup` (`DecisionLookup`), applied in `spec()`.
    - src/factory/graph/worktree.py: `commit_file(worktree, rel_path, message)`.
    - tests/integration/test_migrations.py: head is 0006; 0006 up and down checked.
    - docs/build-plan.md (subtasks ticked), CLAUDE.md (layout).
- Design (decision 0057):
  - LangGraph 1.2.21 confirmed from source and probes: `invoke(Command(update=..., goto="<node>"), thread)` resumes a thread whose chain ended. The update is applied, the node runs, and the normal edges follow. If that node raises, `invoke(None)` still runs it, even though `get_state().next` is empty.
  - `record_answer` runs in one transaction and only flushes. In order:
    - writes `docs/decisions/<escalation-id>.md` in the story worktree and commits only that file on the story branch;
    - adds one `decisions` row;
    - resolves the escalation (`answer`, `status`, `resolved_at`);
    - marks the task's `attempts` rows `reset_by`;
    - moves the task and story from `escalated` to `in_progress`.
  - Rerunning `record_answer` with the same answer changes nothing. A different answer raises `ResumeError`.
  - `resume_task` does, in order:
    - checks that the chain's checkpoint names this escalation;
    - commits the record;
    - sends `Command(update=resume_update(step), goto=step)`. The stop is cleared, and tries, context restarts, fingerprint counts, and the revise count are reset.
  - An interrupted resume carries on from the checkpoint. A chain that already ended after the resume is not run again.
  - `resume_step`:
    - a test run at the retry limit resumes at `implement`;
    - a critic block, or the revise cap at critique, resumes at `plan`;
    - any other stop reruns its step, in a new session.
  - Bundles get the story's decisions through `database_decision_lookup`. `RecordedAnswers` is a live `Mapping` for `RpiContext.answers`, so an answered question no longer stops the task.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_escalation_resume.py` → `43 passed in 21.74s`. Covered:
    - decision row and escalation resolved; file created and committed alone (another change stays uncommitted);
    - attempts reset with the rows kept, another task untouched, a new failure counts from 1; statuses moved;
    - repeat with the same answer: no new commit or row; a file left by a rolled-back record is reused; a different answer is refused;
    - five refusal cases write nothing;
    - `append_decision` dedupe; decisions in the bundle only when present; story order and scoping; live `RecordedAnswers`;
    - `resume_step` (12 cases) and `resume_update`;
    - real chain:
      - a task stuck three times is resumed, runs only `implement` and `test_run`, and finishes with the answer in the bundle;
      - the same failure after the answer counts as attempt 1 again (`attempts` table and state counts);
      - an answered question resumes research, with the answer in every later bundle;
      - no work starts when the record fails;
      - another escalation's ID is refused, and so is a chain with no checkpoint;
      - an interrupted resume continues;
      - a finished resume runs nothing again.
  - Mutation checks: 20 of 20 caught, each on test_escalation_resume.py with the original restored; `git status` showed only this task's files afterwards. The mutants:
    - the count ignores reset rows; the reset marks nothing; state counts kept; revise count kept;
    - the test run reruns itself; a critic block reruns critique;
    - no commit; not resolved; no answer on the row; statuses untouched; a different answer allowed; an empty answer allowed; the file rewritten every time;
    - the bundle drops decisions; no decision lookup; dedupe off; answers not live;
    - another escalation accepted; an interrupted resume not continued; the graph resumed before the record.
  - `uv run --env-file .env pytest` → `1435 passed, 9 skipped, 1 warning in 177.69s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new). It includes the PostgreSQL migration test (`tests/integration/test_migrations.py`, 5 passed).
  - `uv run mypy src/` → no issues in 64 files. `mypy --strict` on test_escalation_resume.py passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - `alembic check` → no new upgrade operations; the dev database is upgraded to 0006.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0057. Marked "flag if wrong":
  - the decision file is named `<escalation-id>.md`, written in the story worktree, and committed on the story branch;
  - attempts are reset by marking `reset_by`, not deleting (deleting would lose data, which is the owner's call under decision 0056);
  - the bundle carries the whole story's decisions;
  - the resume-step exceptions: test run → implement, critic block or revise cap → plan.
- Issues found: my first `reset_by` used `ON DELETE RESTRICT`, which broke decision 0014's rule. `test_db_models` and the migration test caught it, and it now cascades.
- Open questions:
  - New: none beyond the "flag if wrong" items in decision 0057.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S6-T1):
  - Resume a stopped smoke task with `resume_task(graph, escalation_id, answer.text, session_factory=, config=, author=answer.author)`. The task's chain must be built with `RpiContext(answers=RecordedAnswers(sf, run_uuid), decision_lookup=database_decision_lookup(sf))`. The thread is `task_thread(run_id, task_key)`.
  - Not built yet:
    - brief §7.10 step 6: an answer that changes an input document needs a pack pull request and a new readiness check;
    - nothing sets a task or story to `escalated`, or gives the story's slot to the next ready story (scheduler, E3);
    - `resume_task` is synchronous, like the RPI chains today.
  - Your local `factory.yaml` still has placeholder `owner`, `release_approver`, and `app_repo` values.

---

## 2026-11-16 · E2-S4-T3 · Answer polling · Done

- Commit: 5006e3d ("E2-S4-T3: answer polling, reminders, and the plan-approval gate")
- Files changed:
  - New: src/factory/escalation/poll.py, tests/unit/test_answer_polling.py, docs/decisions/0055-answer-polling.md.
  - Changed:
    - src/factory/rpi/nodes.py: `PlanApprovalRequest` and `RpiContext.request_plan_approval`; `await_plan_approval` opens the issue, then asks for the answer.
    - src/factory/rpi/reviews.py: `record_verdict(..., reviewer=)`, default `critic`.
    - src/factory/escalation/github_issues.py: the plan-approval and release bodies now say "then close this issue".
    - tests/unit/fake_github.py: single issue, list and post comments, `add_comment`, `close`, `clock`.
    - tests/unit/test_github_dry_run.py: one body assertion.
    - docs/build-plan.md (subtasks ticked; Files names the decision), CLAUDE.md (layout).
- Design (decision 0055):
  - The issue is read through its local file.
    - A file with a `github` key is a live issue, read through PyGithub (`get_issue`, `get_comments`, `create_comment`; confirmed in pygithub 2.10.0).
    - Any other file is a dry-run issue: its `comments`, then `answer: {author, body}`, plus `state`.
  - One rule for all kinds: the comment is from the answerer (owner, or release approver for releases; logins compared ignoring case), it is in the kind's exact form, and the issue is closed after it. The latest valid comment wins.
  - Other comments give one `answer_ignored` event each per poller. A valid answer on an open issue is `pending`.
  - Reminders go on escalations and plan approvals only.
    - Each is due `reminder_hours` after `created_at` or the last reminder: a GitHub comment, or a dry-run `comments` entry.
    - Each starts with `<!-- factory-reminder -->` and is never an answer.
    - The schedule is read from the issue itself.
  - `check_issue` looks once. `poll_for_answer` loops every `poll_seconds` and returns an `Answer`.
  - A GitHub failure raises `GithubUnavailableError` (`STUCK-PERMISSION`), with no token in the message.
  - `PlanApprovalGate` = `RpiContext(request_plan_approval=gate.request, plan_approval=gate)`.
    - It opens the round's issue and notifies the owner once (marker `notifications/<task>.plan-<round>.json`).
    - It returns `OwnerApproval`, and writes one `plan_reviews` row with reviewer `owner`: revise as an `owner` finding, block with its reason.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_answer_polling.py` → `62 passed in 7.78s`. Covered:
    - answer forms (23 cases);
    - a non-owner is ignored and logged; a comment without `Answer:` is ignored; a valid answer returns its text;
    - an open issue waits for the close; a closed issue with no answer is not answered; the latest valid comment wins; a malformed dry-run answer is ignored;
    - the dry-run file is at `runs/<run>/github/issues/<id>.json`;
    - reminders at 30, 60, and 90 minutes for `reminder_hours: 0.5`, none at 29, 31, 59, 75, or 89, none after the answer; the poll loop posts them as they fall due; none on releases;
    - live: answer then close; an answer after the close is ignored; a reminder comment sets the next due time; a reminder posted as the owner is not an answer; 502 and 403 → `GithubUnavailableError`;
    - gate: the issue is opened and notified once; a failed notification is retried; pass, revise, and block are routed and written once; non-owner and wrong form ignored; rounds are separate issues; live gate;
    - the real chain: a high-risk task opens the issue and ends `awaiting_approval`; after the owner's `pass` and close, the node goes to `implement` and writes the owner row.
  - Mutation checks: 20 of 20 caught, each on test_answer_polling.py with the original restored; `git status` showed only this task's files afterwards. The mutants:
    - owner check off; login compared case-sensitively; close not required; prefix not required; blank text allowed; release approver ignored;
    - reminders read as answers; a late answer allowed; the first answer wins instead of the latest; the reminder interval counted from creation only; reminders on releases; a reminder after the answer;
    - ignored comments logged every time; no sleep;
    - no `plan_reviews` row; `critic` reviewer; notify every time; revise feedback dropped; the dry-run `answer` field ignored;
    - the node never opens the issue.
  - `uv run --env-file .env pytest` → `1392 passed, 9 skipped, 1 warning in 164.87s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 62 files. `mypy --strict` on test_answer_polling.py and fake_github.py passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0055. Marked "flag if wrong":
  - the dry-run answer shape `{author, body}` plus `state: "closed"`;
  - closing is also required for plan approvals and releases ("works the same way");
  - plan-approval issues notify the owner once, like escalations.
- Issues found: the plan-approval and release issue bodies did not tell the answerer to close the issue. Fixed for new issues; files written earlier keep their old text.
- Open questions:
  - New: none beyond the "flag if wrong" items in decision 0055.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S5-T1):
  - `poll_for_answer(Path(escalation.issue_ref), config)` returns `Answer(text=...)`. `text` is the owner's answer without `Answer:`. `comment_id` and `author` say where it came from.
  - Polling does not write `escalations.answer`, `status`, or `resolved_at`, or any `decisions` row. That is E2-S5-T1.
  - Nothing reruns an `awaiting_approval` task yet. Its chain must be invoked again (scheduler, E3); the gate then returns the owner's answer.
  - Your local `factory.yaml` still has placeholder `owner`, `release_approver`, and `app_repo` values.

---

## 2026-11-16 · E2-S4-T4 · Connect a stop to its diagnosis, issue, and notification · Done

- Commit: c8a285e ("E2-S4-T4: connect a stop to its diagnosis, issue, and notification")
- Files changed:
  - New: src/factory/escalation/flow.py, tests/unit/test_escalation_flow.py, docs/decisions/0054-escalation-flow.md.
  - Changed: docs/build-plan.md (subtasks ticked; Files names the decision), CLAUDE.md (layout).
- Design (decision 0054):
  - `EscalationFlow(config, session_factory, context, plan, runner, record_sink=, on_cost=, on_event=)` is the `RpiContext(on_escalation=...)` sink.
  - Steps, in order: `database_escalation_sink`, `run_diagnosis`, `IssueSpec.from_escalation`, `create_escalation_issue`, `issue_ref` = file path, `notify_owner(config, issue_message(path))`.
  - `run()` returns `EscalationOutcome`. `diagnose`, `create_issue`, and `notify` are test seams.
  - `what_was_tried`: one entry per failed test run `attempt-<n>`, in number order. Checks come from the `attempts` rows (sorted), or from `tests-attempt-<n>.json` when no row names them. The log comes from that file. With no failed test run, there is one entry per RPI session file, in chain order.
  - `blocked_work`: bare Jira keys. First the tasks blocked directly or through other blocked tasks, then their stories and the stopped task's own, in plan order.
  - Failures:
    - A diagnosis that raises gives the labeled "not available" text and a `diagnosis_failed` event.
    - A failed notification gives a `notification_failed` event and is tried again on the next run of the flow. An unset webhook gives `notification_skipped`.
    - A failed issue gives an `escalation_issue_failed` event and raises again, so the `escalate` node fails and its rerun tries the issue again.
  - Repeat-safe: the row is written once, the diagnosis outcome and the issue file are reused, and `issue_ref` is written only if it changed. A sent notification leaves `runs/<run>/github/notifications/<escalation-id>.json`, and a rerun that finds it sends nothing.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_escalation_flow.py` → `20 passed in 6.96s`. The smoke-pack test runs SMOKE-3 through the real RPI chain:
    - Setup: FakeAgentRunner (3 implement sessions that never make the tests pass, then a scripted diagnosis), real worktree and pack snapshot, an executor that fails every pytest command with the same error, `database_attempt_recorder`, `database_record_sink`, and a local webhook.
    - Result: the task ends `escalated` with `STUCK-RETRY-LIMIT` after 3 test runs. There is one `escalations` row and one issue file at `runs/<run-id>/github/issues/<escalation-id>.json`.
    - The issue's spec: `STUCK-RETRY-LIMIT`; `what_was_tried` = attempt-1, attempt-2, attempt-3 (3 checks each; 9 `attempts` rows); `SMOKE-4` in `blocked_work`; the labeled diagnosis.
    - `issue_ref` is the file's path. There is one diagnosis session and one diagnosis record. The webhook got one POST naming the file.
    - Rerunning the `escalate` node from its checkpointed input adds no row, issue, diagnosis session, record, or notification, and leaves the issue file byte-identical.
  - Other tests cover:
    - order: row before diagnosis, then the issue, then the notification;
    - the real steps' events;
    - a second escalation gets its own row, issue, and notification;
    - a question reuses its imported row; a question with no row raises;
    - failures: a diagnosis that raises, a failed diagnosis session, a notification that raises (the rerun sends once, then never again), the real webhook answering 502 (the message does not name the URL), no webhook, and an issue that cannot be written (raises `STUCK-PERMISSION`, `issue_ref` stays null, the rerun writes it);
    - live mode against `fake_github`: one GitHub issue, and the notification carries its URL;
    - `what_was_tried` and `blocked_work` rules.
  - Mutation checks: 21 of 21 caught, each on test_escalation_flow.py with the original restored; `git status` showed only the new files afterwards.
    - First pass: 19 of 21. "What was tried empty" was a no-op mutant (`[] or x`), replaced with a real one, which was caught. "Own story left out" exposed a gap: no test put the stopped task's story after another story in plan order. A test was added, and it caught the mutant.
    - The mutants: no row; diagnosis error or notification error escaping; no `issue_ref`; marker ignored or written when unsent; no attempts entries; no session fallback; blocked work not transitive, empty, or missing the own story or the not-in-plan story; sessions unsorted; passed runs counted; issue failure swallowed; attempts sorted as text; no fallback to the test run's failures; `what_was_tried` empty; notify before `issue_ref`; diagnosis rerun each time; log left out.
  - `uv run --env-file .env pytest` → `1330 passed, 9 skipped, 1 warning in 162.70s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 61 files. `mypy --strict` on the test file passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0054. Marked "flag if wrong": the `what_was_tried` format and fallback; `blocked_work` as bare keys that include the task's own story; a failed issue raises instead of letting the task end without one.
- Issues found: none in earlier code.
- Open questions:
  - New: none beyond the "flag if wrong" items in decision 0054.
  - Carried over: E2-S3-T1's two, and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S4-T3):
  - The issue file is at `escalations.issue_ref` in both modes. In live mode its `github` key holds `{repo, number, url}`. In dry-run mode the answer goes in the file's `answer` and `comments` keys, which `create_*` never rewrites.
  - The notification marker folder `runs/<run>/github/notifications/` holds only escalation markers so far. Reminders (`reminder_hours`) need their own record if they must not repeat.
  - No stage node wires `EscalationFlow` yet. `tests/unit/test_escalation_flow.py::test_smoke_task_failing_three_times_ends_with_one_issue` shows the wiring.
  - Your local `factory.yaml` still has placeholder `owner`, `release_approver`, and `app_repo` values.

---

## 2026-11-16 · E2-S4-T2 · Live GitHub issue creation and notification · Done

- Commit: eec7364 ("E2-S4-T2: live GitHub issues with labels, and webhook notifications")
- Files changed:
  - New: src/factory/escalation/notify.py, tests/unit/test_github_live.py, tests/unit/fake_github.py, docs/decisions/0053-github-issue-labels.md.
  - Changed: src/factory/escalation/github_issues.py, CLAUDE.md (layout), docs/build-plan.md (subtasks ticked; Files names the decision and both test files).
  - Outside the list: tests/unit/test_github_dry_run.py (its "live mode raises `NotImplementedError`" test now checks that the template's placeholder `app_repo` is refused), and .env.example (comments on the token's permissions and the webhook payload).
- PyGithub 2.10.0 facts (decision 0053, read in the installed source):
  - `Github(lazy=True).get_repo(...)` makes no request.
  - By default PyGithub pauses 0.25 s between requests and 1 s between writes, and `GithubRetry` retries POST.
  - An `Issue` from a list is not completed. Reading `issue.pull_request` on a plain issue fetches that issue again, so the factory tells a pull request by `/pull/` in its `html_url`.
- Design (decision 0053):
  - Issues go to `app_repo` (`owner/repo` or a github.com URL). A local path or another host raises `GithubUnavailableError`.
  - Idempotency, in order: if the local file exists, return it without a call. Else, if an open issue with the label and exact title exists, record it. Else, create the label if it is missing, then the issue.
  - Live mode writes the same local file, plus `github: {repo, number, url}`. The return value, and so `issue_ref`, is the file path in both modes.
  - `github_retry()`: 3 tries, GETs only, so a retry never opens a second issue.
  - Failures raise `GithubUnavailableError`, which `from_error` turns into `STUCK-PERMISSION`. The message never holds the token, and nothing is written.
  - `send_notification(webhook_url, message)` posts `{"text": message}` using only the standard library. Timeout 10 s, no retry. A `NotificationError` never names the URL.
  - `notify_owner(config, message)` returns `False` when `NOTIFY_WEBHOOK_URL` is unset. `issue_message(path)` builds the text from the issue file.
  - The `create_*` functions do not notify. E2-S4-T4 sends the notification after `issue_ref` (decision 0051).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_github_live.py` → `42 passed in 6.31s`. The real PyGithub client runs over HTTP against a local fake GitHub issue and label API, plus a fake webhook. Covered:
    - Issues: label `factory-escalation`, assignee `owner-gh`, `token` auth, the exact request order (search, labels, label create, issue create; the repo itself is never fetched), and the file's `github` key. Plan approval and release issues get their own labels and assignees.
    - Labels: a missing label is created once, with its colour and description, before the issue. An existing label is not created again.
    - Idempotency: a second call makes no request. An open issue with the same title is reused with exactly one GET. A pull request or closed issue with the same title is not reused. Two escalations open two issues. Dry-run mode never calls GitHub.
    - Failures: 401 → `STUCK-PERMISSION`, no token in the message, nothing written. A 502 on create writes nothing, and the rerun creates the issue. POST is never retried, but GET is retried after a 503. Unreachable GitHub. A blank token. `app_repo` forms accepted and refused.
    - Notifications: the JSON payload and content type, errors without the URL (4xx and 5xx, unreachable), only http(s), a blank message refused, an unset webhook sends nothing, and an issue created and then the owner notified exactly once with the issue URL. The dry-run message names the file.
  - Mutation checks: 23 of 23 caught on the first pass, each on test_github_live.py with the original restored. `git status` showed only the intended changes afterwards. They were: label or assignee not sent, no search, title ignored, PR not skipped, search not open-only or not by label, no local short-circuit, dry run calls GitHub, label never ensured or always created, errors not wrapped, POST retried, `github` key missing, blank token allowed, URL form refused, payload key, owner not notified, URL in cause, any scheme, blank message sent, message without URL, unset webhook sends.
  - `uv run --env-file .env pytest` → `1310 passed, 9 skipped, 1 warning in 150.14s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 60 files. `mypy --strict` on the three test files passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0053. The choices marked "flag if wrong": issues go on `app_repo`; the local file is the `issue_ref` in live mode too; the `{"text": ...}` payload; the label colours. Answered after the task: the webhook is Slack ("let it be slack"), so the payload stays; recorded in decision 0053.
- Issues found: none.
- Open questions:
  - New: none beyond the "flag if wrong" items in decision 0053.
  - Carried over: E2-S3-T1's two (where the diagnosis record goes for the resumed task; budget for a task-budget stop's diagnosis), and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S4-T4):
  - Call order (decision 0051): `create_escalation_issue(spec, config)` → `Path`; store `str(path)` in `escalations.issue_ref`; then `notify_owner(config, issue_message(path))`. This works in both modes.
  - Wrap the notification, because it raises `NotificationError`. To send only once, record that it was sent, for example as an event or a key in the issue file. `create_*` never sends.
  - `create_escalation_issue` may raise `GithubUnavailableError` (`STUCK-PERMISSION`) in live mode. Dry-run never calls GitHub.
  - Tests that need live mode: `open_repo(config, base_url=fake.base_url, retry=0, throttle=False)` with `tests/unit/fake_github.py` (`fake_github()`, `fake_webhook()`, `REPO`, `TOKEN`).
  - Your local `factory.yaml` still has placeholder `owner`, `release_approver`, and `app_repo` values. Live mode refuses the placeholder `app_repo`.

---

## 2026-11-16 · Plan change · New task E3-S7-T3 runs agent sessions inside the builder container

- Asked by the owner ("add the task before the smoke pack is tested on real API"); recorded in decision 0052.
- Why: `BuilderContainerExecutor` is still a stub, and no task built it, so E3-S7-T2's real-agent smoke build could not run.
- Change:
  - New task E3-S7-T3: the session entrypoint in the builder image, and `BuilderContainerExecutor.execute`, with the §7.13 mounts, the non-root user, no Docker socket, only the proxy session key, timeout, and cleanup. It returns `tool_calls` and `guard_blocks`. Its tests use a scripted `TestLLM`, so they make no real model calls.
  - Order in E3-S7: T1, then T3, then T2. E3-S7-T2 now depends on E3-S7-T3, and it names the owner's step before the real-agent build: set `ANTHROPIC_API_KEY` in `.env` and run `docker compose up -d llm-proxy`.
  - E3 now has 14 tasks.
- Commit: the commit titled "Plan change: add E3-S7-T3 to run sessions in the builder container (decision 0052)"
- Files changed: docs/build-plan.md, docs/build-progress.md, docs/decisions/0052-container-executor-task.md
- Checks: documents only; no code changed.
- Next task is unchanged: E2-S4-T2. After it, the next task is E2-S4-T4, not E2-S4-T3.

---

## 2026-11-16 · Plan change · New task E2-S4-T4 connects a stop to its diagnosis, issue, and notification

- Asked by the owner after E2-S4-T1, answering its open question ("let us go with 3"); recorded in decision 0051.
- Change:
  - New task E2-S4-T4: the `escalate` node's sink writes the row, runs the diagnosis, writes the issue, saves `escalations.issue_ref`, and sends the notification. It also fills `what_was_tried` and `blocked_work`.
  - Order in E2-S4: T2, then T4, then T3. E2-S4-T3 now depends on E2-S4-T4. E2-S6-T1 now depends on E2-S4-T4 instead of E2-S4-T1.
  - E2 now has 13 tasks.
- Commit: the commit titled "Plan change: add E2-S4-T4 to connect a stop to its issue (decision 0051)"
- Files changed: docs/build-plan.md, docs/build-progress.md, docs/decisions/0051-escalation-flow-task.md
- Checks: documents only; no code changed.
- Open questions answered: E2-S4-T1's question about where this wiring goes.
- Next task is unchanged: E2-S4-T2. After it, the next task is E2-S4-T4, not E2-S4-T3.

---

## 2026-11-16 · E2-S4-T1 · GitHub issues in dry-run mode · Done

- Commit: aeba0aa ("E2-S4-T1: dry-run GitHub issues for escalations, plan approvals, and releases")
- Files changed:
  - New: src/factory/escalation/github_issues.py, tests/unit/test_github_dry_run.py, docs/decisions/0050-dry-run-github-issues.md.
  - Changed: CLAUDE.md (layout), docs/build-plan.md (subtasks ticked; Files extended with the decision record, the only file outside the list).
- Design (decision 0050):
  - `IssueSpec` holds the plan's fields (stop_code, run_id, story_id, task_id, what_was_tried, raw_error, source_docs, question, options, blocked_work). It adds `escalation_id`, `step`, `detector`, `details`, and `diagnosis`, which must start with `AI-written diagnosis:`.
  - `IssueSpec.from_escalation(request, diagnosis=, ...)` maps an `EscalationRequest`. A question-caused stop uses the agent's question, options, and IDs; any other stop asks `How should the factory continue with this task?`.
  - `create_escalation_issue(spec, config, now=)` writes `runs/<run>/github/issues/<escalation-id>.json` and returns the path. `create_plan_approval_issue` writes `plan-approvals/<task>.plan-<round>.json`. `create_release_issue` writes `releases/<release-id>.json`, assigned to `release_approver`.
  - File: `format`, `kind`, `id`, `title`, `body` (Markdown), `labels`, `assignees`, `state`, `created_at`, `spec`, `comments: []`, `answer: null`.
  - Idempotent: an existing file is returned and never rewritten, so an answer written into it survives a rerun.
  - Live mode raises `NotImplementedError` and writes nothing.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_github_dry_run.py` → `33 passed in 1.28s`. Covered: path under `config.runs_dir(run_id) / "github" / "issues"`; every field and body section; question-caused vs other stops; idempotency (same bytes, one file, answer kept, a changed spec writes nothing); two escalations → two files; no temp file left; UTF-8 with LF; label required; unsafe IDs, blanks, unknown stop code, and extra keys refused; story-level issue; backticks in the raw error cannot break the fence; live mode; plan approval and release paths, fields, idempotency, and validation; three separate folders.
  - Mutation checks: 17 run, 16 caught on the first pass. "wrong label" survived because the tests compared against the module's own constant, so literal label values were added → caught. "cited not deduped" survived because `_clean` already dedupes, so the redundant filter was removed from the source.
  - `uv run --env-file .env pytest` → `1268 passed, 9 skipped, 1 warning in 150.86s` (skips: builder-image tests; warning: the SDK's pydantic notice, not new).
  - `uv run mypy src/` → no issues in 59 files; `mypy --strict tests/unit/test_github_dry_run.py` passes; `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0050. The choices marked "flag if wrong": the release ID is the caller's; the dry-run file shape (`answer`, `comments`); the fixed question and no invented options for non-question stops.
- Issues found: none.
- Open questions:
  - New: no task in the plan names the wiring of the `escalate` node's `on_escalation` sink to the issue (write the row, run the diagnosis, call `create_escalation_issue`, and store the path in `escalations.issue_ref`). Should it go in E2-S4-T2, E2-S5-T1, or a new task?
  - Carried over: E2-S3-T1's two (where the diagnosis record goes for the resumed task; budget for a task-budget stop's diagnosis), and all of E2-S2-T3's and E2-S2-T1's.
- Notes for the next task (E2-S4-T2):
  - Live mode replaces the `NotImplementedError` in the three `create_*` functions. Titles are already unique per issue (`escalation_title`, `plan_approval_title`, `release_title`), so search for an open issue by title.
  - The labels are the constants `ESCALATION_LABEL`, `PLAN_APPROVAL_LABEL`, and `RELEASE_LABEL`. The body functions (`escalation_body(spec, owner)`, ...) produce the live issue's body.
  - `GITHUB_TOKEN` is required by `load_config` only when `github.dry_run: false` (E0-S2-T1). Your local `factory.yaml` still has placeholder `owner`, `release_approver`, and `app_repo` values.

---

## 2026-11-16 · E2-S3-T1 · Diagnosis agent session · Done

- Commit: 7d2bee6 ("E2-S3-T1: diagnosis session writes a short AI-labeled explanation")
- Files changed:
  - New: src/factory/agents/prompts/diagnosis.md (the first role prompt in `PROMPTS_DIR`), src/factory/escalation/diagnosis.py, tests/unit/test_diagnosis.py, docs/decisions/0049-diagnosis-session.md.
  - Changed: CLAUDE.md (layout), docs/build-plan.md (subtasks ticked; Files extended with the decision record, the only file outside the list).
- SDK facts (decision 0049, read in the installed `openhands-tools` 1.62.0):
  - `read_file`, `list_directory` (Gemini-style tools), `glob`, and `grep` are built with `ToolAnnotations(readOnlyHint=True, destructiveHint=False)`.
  - `file_editor`, `write_file`, `edit`, `apply_patch`, and `terminal` write files or run commands.
  - `resolve_tool(spec, conv_state)` needs only `conv_state.workspace.working_dir`, so the test resolves each spec and checks the annotation.
- Design (decision 0049):
  - `run_diagnosis(escalation, runner, *, config, record_sink=, on_cost=, on_event=)` returns text that starts with `AI-written diagnosis:`. The factory adds the label, not the agent.
  - Output `Diagnosis` = `explanation` (1 to 1200 characters), up to 10 `evidence` entries, and up to 5 `unknowns`.
  - Read-only in three layers: only the four read-only tools (`check_read_only` refuses any other); the guard policy has no editable paths; the bundle names only the escalation, the scrubbed config (no `env`), the trace ID, the story's test logs, and the task's `rpi_dir` (session files with their tool calls).
  - Budget stop = limit `task_budget_usd` or `budget_stop_ratio` from the limit check, or the runner's `BudgetExhaustedError`. Such a stop saves no record. Every other escalation saves `<run>/<story>/<task>/diagnosis/<n>`.
  - A failed, stopped (including `context_limit`), or unstartable session gives `AI-written diagnosis: not available; <why>...` and a `diagnosis_failed` event. The escalation is never blocked.
  - Repeat-safe: `rpi_dir/diagnosis-<escalation-id>.json` is reused on a rerun; the cost goes to `on_cost` once per session name.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_diagnosis.py` → `33 passed in 11.27s` (FakeAgentRunner). Covered:
    - Label: present once and first, also when the agent leaves it out; evidence and unknowns listed after it.
    - Length: the explanation is capped at 1200 characters (1201 refused, empty refused, 11 evidence entries refused); the whole text stays under 2900 characters.
    - Permissions: the session runs as `diagnosis` with the `Diagnosis` schema on its tier. The bundle has exactly the listed keys, and its `read_only` holds the logs and task folders. The four tool specs resolve through the SDK to tools with `readOnlyHint=True`. `file_editor`, `write_file`, `edit`, `terminal`, and `apply_patch` are refused. The edit guard blocks a `file_editor create` under the diagnosis policy and allows `view`. No secret is in the bundle, including one placed outside `env`.
    - Records: a work escalation saves one row (SQLite, `database_record_sink`) with the story's and task's IDs, role `diagnosis`, status `done`, and the notes. Each of 8 work escalation kinds saves one record: retry, story_minutes, run_hours, stall, context_restarts, session timeout (real `session_limit`), question, and guard.
    - Budget stops: a task budget stop (a real `BudgetTracker.task_check` after real spend), a run budget stop (`run_check`), and the runner's `BudgetExhaustedError` (real `from_error`) each save none and still return labeled text. Same code and detector with `story_minutes` is a work escalation.
    - Failures: a failed session gives labeled unavailable text, a `diagnosis_failed` event, and a `failed` record. A `context_limit` stop is reported after one session, not restarted. A runner that raises gives labeled text and no record. An escalation with no task is refused.
    - Reruns: same text, one session, one record row, one event, one `costs` row. A second escalation of the task is diagnosis 2 (`PROJ-3.diagnosis-2.json`). Notes naming `src/cache.rs` are dropped and the record is `failed`, with `record_notes_dropped`.
  - Mutation checks: 20 of 20 caught. Each was run on test_diagnosis.py with the original restored, and `git status` showed no change in src/ afterwards. The first pass caught 19 of 20. The survivor was "config not scrubbed", so `test_secrets_outside_env_are_scrubbed_too` was added; rerun → caught.

    | Mutation | Failed |
    |---|---|
    | label dropped | 6 |
    | budget limits ignored | 3 |
    | budget errors ignored | 1 |
    | budget told by stop code | 6 |
    | record on budget stop | 3 |
    | no record | 14 |
    | rerun not reused | 1 |
    | terminal allowed | 3 |
    | read-only check off | 1 |
    | env in config | 1 |
    | config not scrubbed | 1 (after the added test) |
    | errors not caught | 1 |
    | no cost | 1 |
    | session number fixed | 1 |
    | no failed event | 1 |
    | policy allows edits | 2 |
    | no length cap | 1 |
    | wrong role | 18 |
    | no trace id | 1 |
    | failed counted as done | 1 |

  - `uv run --env-file .env pytest` → `1235 passed, 9 skipped, 1 warning in 151.22s`. The skips are the builder-image tests. The warning is the SDK's pydantic `ReadOnly` notice in test_context_limit.py, not new.
  - `uv run mypy src/` → no issues in 58 files. `mypy --strict tests/unit/test_diagnosis.py` passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0049. The items marked "flag if wrong" were decided inside the task:
  - Traces = trace ID + the task's session files, not the Langfuse API.
  - 1200 characters as "short".
  - No restart on a `context_limit` stop.
  - `BudgetExhaustedError` counts as a budget stop.
  - The record is task-level (`<task>`, not `-`).
  - `escalations.question` is not overwritten with the diagnosis.
- Issues found:
  - `database_escalation_sink`'s docstring says the diagnosis replaces the row's `question`. It does not (decision 0049 item 10). The docstring was left as is because the file is outside this task.
- Open questions:
  - New:
    - Decision 0049 item 6: a task-level record reaches tasks blocked by the stopped task, but not the stopped task itself when it resumes. Should E2-S5 pass the diagnosis to the resumed task with the answer, or should the record be story-level instead?
    - A task budget stop leaves no task budget for its own diagnosis, so on the real runner that diagnosis is always "not available (BudgetExhaustedError)". Should a diagnosis session be charged elsewhere (run-level)?
  - Carried over: all of E2-S2-T3's (the `context_fraction`/`context_restarts` lines for the local `factory.yaml`, the proxy's `max_input_tokens`) and E2-S2-T1's.
- Notes for the next task (E2-S4-T1):
  - `IssueSpec` should take the diagnosis text from `run_diagnosis(...)`, which always starts with `AI-written diagnosis:`.
  - The `EscalationRequest` fields map to it: `code`, `run_id`, `story_key`, `task_key`, `step`, `reason`, `detector`, `details`, `question_id`.
  - Nothing calls `run_diagnosis` yet. The `escalate` node's `on_escalation` sink is the place: write the row (`database_escalation_sink`), then run the diagnosis, then write the issue.
  - The escalation ID is stable across reruns, which suits the issue's idempotency check.

---

## 2026-11-16 · E2-S2-T3 · Context limit: end the session and start a fresh one · Done

- Commit: 55dad4f ("E2-S2-T3: context limit ends a session and starts a fresh one")
- Files changed:
  - New: tests/unit/test_context_limit.py, docs/decisions/0048-openhands-context-usage.md.
  - Changed: src/factory/config.py, factory.yaml.example, tests/fixtures/smoke-pack/smoke-factory.yaml, src/factory/agents/runner.py, src/factory/agents/openhands_runner.py, src/factory/agents/fake_runner.py, src/factory/rpi/nodes.py, src/factory/spec/bundles.py, CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
  - Outside the Files list, and why:
    - `tests/unit/test_limits.py`: it pins the whole `STOP_REASONS` set, which now has `context_limit` (2 lines).
    - `tests/unit/test_openhands_runner.py`: two scripted outcomes report model calls, so they now carry a context window; without one the runner rightly writes `context_window_unknown`.
    - `docs/decisions/0047-stall-watchdog.md`: the item 4 note the previous entry asked for.
- SDK facts (decision 0048, read in the installed `openhands-sdk` 1.62.0 and probed offline on a real `LocalConversation`):
  - Per-call usage: `LLM.metrics.token_usages[-1]` has `prompt_tokens` and `context_window`. `prompt_tokens` includes cache reads and writes (LiteLLM's Anthropic mapping).
  - Window: `context_window` = `LLM.effective_max_input_tokens`, from the proxy's `/v1/model/info` or LiteLLM's model map. The local map gives 1,000,000 for all three tier models and for `anthropic/claude-haiku-5-5`. The SDK gives the window, so the owner did not need to be asked.
  - Stopping: `Conversation(callbacks=[...])` plus `pause()` from the callback works, because the state lock is re-entrant. The step's tool calls finish, and no further model call is made.
  - Condenser: off by default (`Agent.condenser = None`). `run_agent` now refuses an agent that has one.
- Design (decision 0048):
  - `ContextGuard` pauses the session at `prompt_tokens >= ceil(context_fraction × window)`. The result is `stopped`, `stop_reason` `context_limit`, with `context_tokens` and `context_window`, plus a `context_limit` event.
  - A session that finishes on that same step is `done`. When the pause and the turn limit fall on one step, the context stop wins.
  - The chain's `context_restart` keeps the record and the worktree and runs the same step with `previous_session` in its bundle. It counts `context_restarts`, not `step_tries`, and writes a `context_restart` event with the token counts. Restart `context_restarts + 1` escalates with `STUCK-LIMIT` (`limit: context_restarts`, token counts in the details).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_context_limit.py` → `33 passed in 25.42s`. Covered:
    - Config: defaults 0.5 and 2 when the keys are left out; both shipped configs set them; bounds (0 and 1.5 refused, 1 allowed; -1 refused, 0 allowed).
    - SDK (real `LocalConversation` on a scripted `TestLLM`):
      - 499,999 tokens runs to `finish`. Exactly 500,000 stops after that step, with 3 calls and no 4th, and the step's think call ends `ok`.
      - The fraction comes from the request.
      - `finish` on the crossing step is `done`.
      - Turn limit on the same step: `context_limit` wins.
      - An unknown window (0) never stops the session.
      - A condenser is refused.
      - The guard fires once.
    - Runner: the request carries `context_fraction` 0.5. The result has `stop_reason` `context_limit` and the counts. The `context_limit` event has prompt tokens 520,000, window 1,000,000, and limit 500,000. No context event under the limit; `context_window_unknown` for a 0 or missing window; nothing with no model call.
    - Chain (FakeAgentRunner over a git worktree):
      - Research over the limit runs again. The second bundle equals the first plus `previous_session`: the researcher/1 record, `stopped`, with its notes. Later steps get none.
      - Implement over the limit: its edit to `src/cache.rs` survives to the end, and the second bundle's record shows `filesChanged` `["src/cache.rs"]`. Records: implementer/1 `stopped`, implementer/2 `done`.
      - FAILED, ctx, FAILED, ctx, done finishes with `attempts_per_check` 3. ctx then 3 FAILED still escalates with `STUCK-RETRY-LIMIT`.
      - A third context stop escalates with `STUCK-LIMIT` at `research` and the token counts, after exactly 3 sessions, each with a `stopped` record. `context_restarts: 0` escalates on the first stop.
      - Restarts are counted per step (2 each in research, plan, and critique, and the task finishes).
      - A crash right after the restart event resumes without rerunning researcher/1. Running the node twice from its checkpoint gives the same update and no new session.
  - Mutation checks: 19 of 19 caught (each run on test_context_limit.py, originals restored, `git diff --stat src/` unchanged after):

    | Mutation | Failed |
    |---|---|
    | guard fires only past the limit | 4 |
    | guard never pauses | 3 |
    | turn limit wins over the context stop | 1 |
    | finished session counted as a context stop | 1 |
    | `stop_reason` ignores the context stop | 3 |
    | fraction not passed to the executor | 1 |
    | no `context_limit` event | 1 |
    | no `context_window_unknown` event | 2 |
    | condenser allowed | 1 |
    | context stop treated as a try | 8 |
    | cap off by one | 3 |
    | no `previous_session` in the state | 4 |
    | restarts not reset on success | 1 |
    | retry keeps `previous_session` | 1 |
    | no token counts in the escalation | 1 |
    | no `context_restart` event | 5 |
    | no implement record on the stop | 1 |
    | bundle drops `previous_session` | 4 |
    | fake keeps no bundle copy | 5 |

    The "treated as a try" mutation first broke the syntax (an empty `if`); it was rerun with `pass` as the body.
  - `uv run --env-file .env pytest` → `1202 passed, 9 skipped in 152.33s` (the skips are the builder-image tests). The smoke run and the PostgreSQL tests are included.
  - `uv run mypy src/` → no issues in 57 files. `mypy --strict` on the three changed or new test files passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0048. The items marked "flag if wrong" were decided inside the task. Notable ones:
  - The context stop wins over a turn limit on the same step.
  - An unknown window does not stop the session; it writes `context_window_unknown` instead.
  - Restarts are counted per run of a step and reset when the step succeeds. A failed try keeps the count but clears `previous_session`.
- Issues found: none outside the task.
- Open questions:
  - New:
    - **Owner action:** add `context_fraction: 0.5` and `context_restarts: 2` under `limits` in the local `factory.yaml`. Until then the defaults (the same values) apply.
    - With a 1,000,000-token window, 0.5 means a session ends at 500,000 prompt tokens, so the limit is a backstop only. Lower `context_fraction` if you want it tighter.
    - To confirm on the first live session: the `max_input_tokens` the running proxy reports through `/v1/model/info`.
  - Carried over: all of E2-S2-T1's (measured cost and turns for decision 0013, decision 0041's strictness, Rust toolchain, placeholder `app_repo`, package downloads under `network: none`, `commit_sha` owner, decision 0044's known limits).
- Notes for the next task (E2-S3-T1):
  - A context-restart escalation is `STUCK-LIMIT` with `details.limit` = `context_restarts`, `prompt_tokens`, `context_window`, `context_fraction`, and `limit_tokens`. Under decision 0039 it is a work escalation, so its diagnosis saves a handoff record under the story.
  - The diagnosis session runs through the same runner, so it gets the context limit too. It is a run-level session (decision 0038), not an RPI step, so a `context_limit` result there needs its own handling. Nothing restarts it yet.
  - `FakeCall.bundle` holds each fake session's bundle as it was at the call.

---

## 2026-11-15 · E2-S2-T2 · Stall watchdog · Done

- Commit: f2416b9 ("E2-S2-T2: stall watchdog with one restart from checkpoint")
- Files changed:
  - New: src/factory/checks/watchdog.py, tests/unit/test_watchdog.py, docs/decisions/0047-stall-watchdog.md.
  - Changed: src/factory/rpi/nodes.py (outside the Files list: the `rpi_session_started` event, decision 0047), CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
- Owner's answers this session (decision 0047, items 2–4):
  - Restart in-process: a supervisor interrupts the hung work through a hook, waits for the node to return, then resumes from the checkpoint.
  - The one restart comes back after progress. Only two stalls in a row with no progress between them escalate.
  - Activity seam: the watchdog takes extra activity sources. The chain writes `rpi_session_started`. Until live session activity is plugged in, a session longer than `stall_minutes` counts as a stall.
- Design (decision 0047):
  - `StallWatchdog.for_run(config, session_factory, run_uuid, limits=, extra_activity=, on_event=, now=)`.
  - `poll()` returns `OK`, `WAITING`, `RESTART` (writes `stall_restart`), or `LIMIT` (writes `stall_limit` and sets a pending `STUCK-LIMIT` signal with `limit: stall_minutes`).
  - Activity is the run's newest `events` row, leaving out the watchdog's own events. Progress also leaves out `rpi_session_started`, so a session that hangs every time still reaches the limit.
  - `waiting_for_owner(limits)`: no time counts while the run clock is paused for the owner.
  - `watchdog.check` (a `StopCheck`) returns the pending signal once, so the resumed step escalates through the `escalate` node.
  - `RunSupervisor(watchdog, run, interrupt, poll_seconds=60, stop_timeout_seconds=300)`: `StallError` (`STUCK-LIMIT`) if the worker does not stop after the interrupt, or a limit is never consumed.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_watchdog.py` → `19 passed in 5.33s` (stable over 5 runs). Covered:
    - No stall at 29:59; restart at exactly 30:00. The restart resets the timer (29:59 after it is OK). The second stall gives `STUCK-LIMIT`, returned once.
    - Activity resets idle time. Progress after a restart gives the restart back. A session start is activity but not progress. The watchdog's own events are not activity.
    - Three days of waiting for the owner is not a stall; the clock restarts at the end of the wait. `waiting_for_owner` follows `Limits.task_ended`.
    - `events` source: only this run's rows, watchdog rows left out, time-zone-aware.
    - Supervisor: a run with no stall runs once. A stalled run is interrupted and resumed once, and the interrupted error is kept, not raised. A worker that does not stop raises `StallError`. An unconsumed limit raises `StallError`.
    - Real RPI chain (FakeAgentRunner): research hangs once → restart from checkpoint, baseline tests not repeated, task `done`. Research hangs twice → `STUCK-LIMIT` via `escalate` at `research`, `details.limit` = `stall_minutes`.
  - Mutation checks: 13 of 13 caught (originals restored, diff checked after):

    | Mutation | Failed |
    |---|---|
    | stall fires late | 9 |
    | restart keeps old baseline | 1 |
    | progress never gives restart back | 1 |
    | waiting ignored | 1 |
    | signal returned forever | 2 |
    | own events are activity | 2 |
    | session start is progress | 4 |
    | no interrupt | hangs (run timed out) |
    | unconsumed not detected | 1 |
    | never reaches limit | 7 |
    | no session-start event | 1 |
    | interrupted error raised | 4 |
    | waiting reads running only | 1 |
  - `uv run --env-file .env pytest` → `1169 passed, 9 skipped in 123.73s` (the skips are the builder-image tests).
  - `uv run mypy src/` → no issues in 57 files. `mypy --strict tests/unit/test_watchdog.py` passes. `ruff check` and `ruff format --check` pass on src, tests, and hooks.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Decisions: 0047. Items 1 and 5–10 were decided inside the task, so flag any that are wrong. Notable ones:
  - The stall fires at its value (`>=`).
  - The watchdog's state is in memory, so a process restart gets a fresh restart.
  - A stall outside the RPI chain ends in `StallError`, not the `escalate` node.
- Issues found: none outside the task.
- Open questions:
  - New: none.
  - Carried over: all of E2-S2-T1's (measured cost and turns for decision 0013, decision 0041's strictness, Rust toolchain, placeholder `app_repo`, package downloads under `network: none`, `commit_sha` owner, SDK per-step prompt tokens for E2-S2-T3, decision 0044's known limits).
- Notes for the next task (E2-S2-T3):
  - The SDK per-step token reading needed for `context_fraction` may also give the live session activity source the watchdog needs (decision 0047, item 4). If it does, note it there.
  - A context restart writes a new `rpi_session_started`. That is activity, not progress, which is right for the watchdog.
  - Nothing runs `RunSupervisor` yet. E3's run loop wires `StallWatchdog.for_run`, `watchdog.check` in `stop_checks`, and a real `interrupt`.

---

## 2026-11-15 · Plan change · `story_minutes` optional, on by default

- Asked by the owner after E2-S2-T1 ("make the story minutes optional but on by default"); recorded in decision 0046.
- Change:
  - `limits.story_minutes` may be left out (it is then 120) or set to `null` (no story time limit).
  - Task times and the `task_over_target` warning are kept either way.
  - With `null`, a pack policy that sets `story_minutes` fails readiness with `STUCK-CONFLICT`.
- Commit: the commit titled "Plan change: story_minutes optional, on by default (decision 0046)"
- Files changed:
  - src/factory/config.py, src/factory/checks/limits.py, src/factory/checks/readiness.py
  - factory.yaml.example, tests/fixtures/smoke-pack/smoke-factory.yaml
  - docs/factory-brief.md (§6 comment, §7.10 row), docs/decisions/0046-story-minutes-optional.md, docs/build-plan.md (note on E2-S2-T1), CLAUDE.md
  - tests/unit/test_config.py, tests/unit/test_readiness.py, tests/unit/test_limits.py
- Checks:
  - `uv run pytest tests/unit/test_config.py tests/unit/test_readiness.py tests/unit/test_limits.py` → `107 passed` (before the strict-typing fix in test_limits; `test_limits.py` alone → `31 passed` after it).
  - `uv run --env-file .env pytest` → `1150 passed, 9 skipped in 124.83s`.
  - `uv run mypy src/` → no issues in 56 files. `mypy --strict` on the three test files passes. `ruff check` passes.
  - Real-pack `factory check` → `READY`. Smoke-pack `factory check` → `READY`.
- Next task is unchanged: E2-S2-T2.

---

## 2026-11-15 · E2-S2-T1 · Story timer and budget tracker · Done

- Commit: the commit titled "E2-S2-T1: limits, timers, budget tracker, and cost rows"
- Files changed:
  - New: src/factory/checks/limits.py, src/factory/db/migrations/versions/0005_cost_session.py, tests/unit/test_limits.py, docs/decisions/0045-limits-timers-and-budget.md.
  - Changed: src/factory/rpi/nodes.py, src/factory/agents/runner.py, src/factory/agents/openhands_runner.py, src/factory/db/models.py, tests/unit/test_db_models.py, tests/integration/test_migrations.py, tests/integration/test_e2e_smoke.py, CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
  - Outside the Files list, and why (decision 0045, "Files outside"):
    - The chain needed `on_cost`, `on_task_end`, and the timeout stop (`rpi/nodes.py`).
    - Timeouts needed `SessionResult.stop_reason` (`runner.py`, `openhands_runner.py`).
    - The owner's cost key needed migration 0005.
    - The smoke run now runs with the limits wired in.
- Owner's answers this session (decision 0045, items 2–5):
  - One loop, so a waiting task means a waiting run.
  - Add a `costs.session` key column.
  - Session spend cap is `budget_usd − spent` (the 90% stop only blocks new work).
  - A session timeout escalates with `STUCK-LIMIT`.
- Design (decision 0045):
  - `Limits.for_run(config, run_id, budget=BudgetTracker(...), on_event=...)` gives `stop_checks()` (run budget, run clock, story timer, task budget) for `RpiContext.stop_checks`, and `task_ended` for the new `RpiContext.on_task_end`.
  - `escalated` and `awaiting_approval` pause the run clock and the story's timers. The next check resumes them.
  - Timers are saved in `runs/<run-id>/limits/timers.json` after every change.
  - `BudgetTracker` sums `costs` rows (run by `run_id`, task by Jira key in the run) and is the runner's `BudgetView`.
  - `database_cost_sink` is the new `RpiContext.on_cost`. It writes one row per session name (role, tier, model, tokens, method). The chain sends a session's cost after saving the session file, and again when a rerun reuses it.
  - `SessionResult.stop_reason` is `max_turns`, `max_budget`, or `timeout`. Only `timeout` stops the task (`STUCK-LIMIT`, not retried).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_limits.py` → `29 passed in 3.70s`. Covered:
    - `story_minutes`: no stop at 119:59, `STUCK-LIMIT` at exactly 120:00, story time summed across its tasks. In the chain, 120 min passing during research escalates at `plan`. 119:59 lets the task finish.
    - Run budget: $134.99 passes; exactly $135.00 (90% of $150) gives `STUCK-LIMIT` from `run_check` and `may_start_story`. In the chain, it stops at `baseline_tests` before any session or container runs. `run_remaining_usd` = $15.
    - Task budget: $1.99 passes, $2.00 stops that task. The other task's `task_check` and the run check are still clear. In the chain, a $2.00 research session escalates at `plan`.
    - `max_turns`: the request carries the tier's 20/40/60, and `MaxIterationsReached` gives `stopped` with `stop_reason` `max_turns`. In the chain, that session is run again and the task finishes.
    - Session timeout: `stop_reason` `timeout`. In the chain, `STUCK-LIMIT` at `plan` with no retry.
    - Task target: no warning at exactly 45:00; one `task_over_target` event past it, never a stop, not repeated over later checks or after a restart.
    - `run_hours`: no stop at 23:59:59, stop at 24:00:00. In the chain, 24 h during research escalates at `plan`.
    - Waiting: 48 h waiting is not counted by the run clock, 3 days not by story or task time. A chain ending `awaiting_approval`, or escalated, pauses both clocks. After 2 days, the next check resumes at 100 min, and 20 more minutes fire `story_minutes` only.
    - Cost rows: one per session, also when a rerun reuses every session, and also when a crash lost the cost write. Another run's costs are not counted. An unknown task or story raises `CostError`.
    - Timers survive a restart (reloaded from the file).
  - Mutation checks (19; originals restored, file diff unchanged after). Every mutation fails at least one test:

    | Mutation | Failed |
    |---|---|
    | run clock fires late | 3 |
    | story timer fires late | 5 |
    | wait does not pause story | 2 |
    | run clock never paused | 3 |
    | warning repeats | 2 |
    | warning at exactly target | 1 |
    | no stop ratio | 2 |
    | task spend is run spend | 2 |
    | cost not idempotent | 2 |
    | run remaining uses stop_at | 1 |
    | timeout not a stop | 2 |
    | timers not saved | 1 |
    | other runs counted | 1 |
    | task_end not called | 4 |
    | cost not sent on reuse | 1 (survived at first; the crash-lost-cost test was added) |
    | cost not sent | 2 |
    | timeout check skipped | 1 |
    | runner drops stop_reason | 3 |
    | timeout reason missing | 1 |
  - `uv run pytest tests/integration/test_e2e_smoke.py` → `11 passed, 1 skipped`. The smoke run with limits, budget, and cost sink wired in: both tasks `done`, no limit stops, exactly 10 `costs` rows named like the 10 records (critic on `strong`), still 10 after a kill and after a rerun.
  - `uv run --env-file .env pytest` → `1142 passed, 9 skipped in 117.48s` (the skips are the builder-image tests).
    - This includes the PostgreSQL migration tests: head is 0005, 0005 backfills `costs.session` with the row ID, and a duplicate is refused.
    - Dev database upgraded `0004 -> 0005`; `alembic check` → `No new upgrade operations detected.`
  - `uv run mypy src/` → `Success: no issues found in 56 source files`. `mypy --strict` on test_limits and test_migrations passes.
  - `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` passes. Real-pack `factory check` → `READY`.
- Decisions: 0045. Items 1 and 6–8 were decided inside the task, so flag any that are wrong. Notable ones:
  - Limits fire at their value (`>=`). The task-target warning fires only past it (`>`).
  - The warning is written at the next step's check, not mid-session.
  - A crash leaves the open timer interval running, so recovery time counts.
- Issues found: none outside the task.
- Open questions:
  - New:
    - **Decision 0013's check could not be done.** No smoke run has used real agents (`BuilderContainerExecutor` is a stub, and the proxy has no `ANTHROPIC_API_KEY`), so there are no measured per-task costs or turns. `task_budget_usd` $2.00 and `max_turns` 20/40/60 are unchanged. The first real-agent run will fill `costs`. The plan's first subtask stays unticked until then.
  - Carried over:
    - Decision 0041's strictness for planner and critic notes.
    - The Rust toolchain in the builder image.
    - The placeholder `app_repo`.
    - Package downloads under `network: none`.
    - Which task commits a task's code (`commit_sha`).
    - To check in E2-S2-T3: the SDK's per-step prompt tokens and the model's context window.
    - Decision 0044's known limits: invalid question files stay in the folder (E2-S5); a limit tripped between `implement` and `test_run` drops that session's handoff record.
- Notes for the next task (E2-S2-T2):
  - The watchdog polls `events`. The chain writes `rpi_session`, `rpi_tests`, and `rpi_task_*` events through `on_event`, and the limits write `task_over_target`.
  - Waiting for the owner must not count as a stall. Use `Limits.story_timer.waiting(story)` and `run_clock.running`, or the task's `escalated` or `awaiting_approval` status, to tell the two apart.
  - Fire with `StopSignal(StopCode.LIMIT, reason, "check", {"limit": "stall_minutes", ...})`, or raise `LimitReachedError`.
  - Inject a clock the way `Limits.for_run(now=...)` does, so tests run on fake time.

---

## 2026-11-15 · E2-S1-T2 · Stop code detection and graph integration · Done

- Commit: the commit titled "E2-S1-T2: stop-code detection and the escalate node"
- Files changed:
  - New: src/factory/escalation/stop_codes.py, src/factory/db/migrations/versions/0004_attempt_source.py, tests/unit/test_stop_codes.py, docs/decisions/0044-stop-code-detection.md.
  - Changed: src/factory/rpi/nodes.py, src/factory/graph/builder.py, src/factory/agents/runner.py, src/factory/agents/openhands_runner.py, src/factory/db/models.py, src/factory/checks/fingerprints.py, tests/unit/test_fingerprints.py, tests/unit/test_hooks.py, tests/unit/test_db_models.py, tests/integration/test_migrations.py, CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
  - Outside the Files list, and why (decision 0044, "Files outside"): tasks run and stop in the RPI chain (`rpi/nodes.py`, `graph/builder.py`), not in the stage stubs. `src/factory/graph/nodes.py`, which is on the Files list, is unchanged. Guard blocks needed `SessionResult.guard_blocks`. The owner's choice of a key column needed migration 0004 and the `record_attempt` change.
- Owner's answers this session (recorded in decision 0044, items 3, 4, 9):
  - Any guard block escalates the task after the session, even a `done` session.
  - `secrets` → `STUCK-SAFETY`; `package`, `network`, `edit`, `tests_run` → `STUCK-POLICY`; an unknown guard → `STUCK-SAFETY`.
  - Double counting on a rerun is prevented by a key column: `attempts.source` with a unique `(task_id, check_name, fingerprint, source)`.
- Design (decision 0044):
  - `stop_codes.py` detects stops with pure functions that return a `StopSignal`. `StopCode` is the existing `db.models` enum, re-exported.
  - A step that finds a stop sets `status: escalating`. The router checks `should_escalate` first from every step and goes to the new `escalate` node. That node hands an `EscalationRequest` to `RpiContext.on_escalation`, then ends `escalated`. The request ID is the question's ID, or a UUID5 of run, task, and escalation number. `database_escalation_sink` writes one `escalations` row per code-detected stop.
  - Before every work step: the drift check (`drift_findings`), then `stop_checks` (the seam for E2-S2's timers and budgets, and for infra checks).
  - After every session: `question_importer`, then `from_questions` (an invalid file or unknown ID → SAFETY), then guard blocks. SAFETY wins.
  - Errors whose class `stop_code` is PERMISSION or LIMIT stop the task: `ProxyUnavailableError`, `BudgetExhaustedError`, and the new `InfrastructureUnavailableError` and `LimitReachedError`. Any other error propagates.
  - The ladder counts per check and fingerprint (`"<fp> <kind> <name>"`). With `on_attempt` (`database_attempt_recorder`), each failure of test run `attempt-N` is recorded once with source `attempt-N`, and the table's counts drive the ladder.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_stop_codes.py` → `72 passed in 4.97s`. Each of the seven codes is triggered on the real RPI graph with `FakeAgentRunner` and routes to `escalate` (last node in the checkpoint history, `step == "escalate"`, one `EscalationRequest`, one `rpi_task_escalated` event naming the step that stopped):
    - RETRY_LIMIT: same failure 3×, failed sessions 3×, 3 revises, 3 invalid plans.
    - The critic's `block` with each of its 4 codes. Critique `pass`, and `revise, revise, pass`, do not escalate.
    - MISSING_INFO: a drift finding (before any work), and a question.
    - CONFLICT: a question.
    - POLICY: a question, and `package`/`network` guard blocks.
    - SAFETY: a `secrets` block, a tampered question file, an agent's SAFETY question, and SAFETY winning over a question.
    - PERMISSION: `ProxyUnavailableError` from the runner, and an infra check raising.
    - LIMIT: `BudgetExhaustedError`, 3 limit checks (story time, run budget, task budget), and `LimitReachedError`.
    - Also: question rows imported after every session; `attempts` rows per check, written once on a node rerun; the `escalate` node is repeat-safe; the sink writes one row.
  - Mutation checks (18; originals restored, file diff unchanged after). Failures per mutation:

    | Mutation | Failed |
    |---|---|
    | guard blocks ignored | 4 |
    | invalid questions ignored | 3 |
    | router skips `escalate` | 35 |
    | errors never stop | 8 |
    | stop checks not run | 5 |
    | `on_attempt` ignored | 2 |
    | secrets → POLICY | 4 |
    | drift not checked | 1 |
    | no escalation handed on | 27 |
    | errors may claim RETRY_LIMIT | 6 |
    | SAFETY does not win | 1 |
    | sink writes question rows | 1 |
    | random escalation ID | 1 |
    | attempts not idempotent | 2 |
    | count not per check | 3 |
    | drift ignores ACs | 1 |
    | questions not imported | 4 |
    | unknown guard → POLICY | 1 |
  - `uv run --env-file .env pytest` → `1112 passed, 9 skipped in 113.80s` (the skips are the builder-image tests). This includes the PostgreSQL migration tests: head is 0004, 0004 backfills `source` with the row ID, and the unique key refuses a duplicate. Dev database upgraded `0003 -> 0004`; `alembic check` → `No new upgrade operations detected.`
  - `uv run mypy src/` → `Success: no issues found in 54 source files`. `mypy --strict` on test_stop_codes, test_fingerprints, and test_migrations passes. test_db_models has the same 2 `no-untyped-call` errors it had before this task.
  - `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` → `118 files already formatted`. Real-pack `factory check` → `READY`.
- Decisions: 0044. Items 1, 2, and 5–8 were decided inside the task, so flag any that are wrong. Notable ones:
  - The ladder now keys counts per check, so one output failing a test and lint counts twice, separately.
  - Errors may carry only PERMISSION or LIMIT.
  - A blocked session is not tested.
- Issues found: none outside the task.
- Open questions:
  - New (decision 0044, "Known limits"):
    - A session timeout is still retried, not `STUCK-LIMIT`; E2-S2-T1 can mark it.
    - An invalid question file stays in the folder and stops the task again after an answer; E2-S5 must move it aside.
    - A limit tripped between `implement` and `test_run` drops that session's handoff record.
  - Carried over:
    - Decision 0041's strictness for planner and critic notes.
    - The Rust toolchain in the builder image.
    - The placeholder `app_repo`.
    - Package downloads under `network: none`.
    - Which task commits a task's code (`commit_sha`).
    - To check in E2-S2-T3: the SDK's per-step prompt tokens and the model's context window.
- Notes for the next task (E2-S2-T1):
  - Plug the story timer, run clock, run budget (90%), and task budget into `RpiContext.stop_checks`. Each is a `Callable[[state], StopSignal | None]`, run before every work step, and may raise `LimitReachedError` instead of returning a signal.
  - `BudgetExhaustedError` from the runner already stops with `STUCK-LIMIT`.
  - `StopSignal(StopCode.LIMIT, reason, "check")` is the shape to return.
  - The e2e smoke test (`tests/integration/test_e2e_smoke.py`) does not wire `question_importer`, `on_escalation`, or `on_attempt` yet. Do that when the build stage wires the database.

---

## 2026-11-15 · E2-S1-T1 · Error fingerprinting · Done

- Commit: the commit titled "E2-S1-T1: error fingerprints and attempt counts"
- Files changed:
  - New: src/factory/checks/fingerprints.py, tests/unit/test_fingerprints.py, docs/decisions/0043-error-fingerprints.md.
  - Changed: CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
  - Outside the Files list, and why (decision 0043 item 4): src/factory/rpi/test_runner.py and src/factory/rpi/nodes.py now default to `error_fingerprint` instead of `stub_fingerprint`, which was documented as standing in until this task and is removed. tests/unit/test_test_runner.py replaces the stub's test with one for the real default.
- Design (decision 0043):
  - `normalize_error` replaces, in order: paths (quoted first, then Windows, POSIX, and relative paths with an extension) → `<path>`; timestamps → `<time>`; UUIDs and hex IDs → `<uuid>`/`<hex>`; numbers → `<n>`. Numbers inside names are kept (`E501`, `E0308`, `py312`, `v1.2.3`, `ac_007__unit__`). ANSI codes are removed and spacing and blank lines are normalized.
  - It repeats one pass to a fixed point. A seeded fuzz found single-pass normalization not idempotent in 13,669 of 50,000 run-together cases. After the change it is 0 of 50,000.
  - `fingerprint` hashes exactly what it is given (SHA-256 hex). `error_fingerprint` normalizes, then hashes.
  - `record_attempt` and `attempt_count` match `tasks.id`, `check_name`, and the fingerprint exactly. They only flush, and raise `AttemptError` for an unknown task or a malformed argument.
- Checks:
  - Done-when: `uv run pytest tests/unit/test_fingerprints.py` → `82 passed in 1.04s`. That includes `test_path_line_and_timestamp_only_differ` (same hash for `2026-11-15 14:20:01 File "C:\work\src\cache.py", line 42: ValueError: empty key` and `2026-12-01 03:07:44 File "/srv/build/app/store.py", line 7: …`), 8 realistic same-error pairs (Python traceback with a spaced Windows path, pytest, mypy, rustc, Rust panic, log line, git SHA, ANSI), and 7 different-error pairs kept apart. Counts go 1 → 2 → 3 in `attempts`, are kept separate per task, check, and fingerprint, and roll back with the transaction.
  - Idempotence: 21 fixed cases plus a seeded fuzz of 5,000 run-together token strings.
  - Mutation checks (originals restored; file diff empty after): no path rules `15 failed`; no relative paths `7 failed`; no timestamps `3 failed`; no hex IDs `3 failed`; no numbers `13 failed`; numbers inside names stripped `4 failed`; single pass `1 failed`; count ignores check `1 failed`; count ignores task `1 failed`; no flush `1 failed` (after the autoflush-off test was added; it survived at first); unknown task allowed `1 failed`; `fingerprint` normalizes `1 failed`.
  - `uv run pytest tests/unit/test_test_runner.py tests/unit/test_rpi_chain.py` → `88 passed`.
  - `uv run --env-file .env pytest` → `1034 passed, 9 skipped in 119.52s` (the skips are the builder-image tests). `uv run mypy src/` → `Success: no issues found in 52 source files`. `mypy --strict` on the 2 changed test files passes. `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` → `115 files already formatted`. Real-pack `factory check` → `READY`.
- Decisions: 0043. Every item was decided inside the task, so flag any that are wrong. Notable ones:
  - All bare numbers are removed, so `assert 3 == 4` and `assert 3 == 5` share a fingerprint, as §7.10 says.
  - A bare file name with no directory (`a.py:3`) is kept.
  - An unquoted Windows path with a space is replaced only up to the space.
- Issues found: none outside the task.
- Open questions:
  - New, for E2-S1-T2 (decision 0043): `record_attempt` is not idempotent on a node rerun, because `attempts` has no key for one attempt. Should the caller guard it, or should a key column be added (a migration)?
  - Carried over: decision 0041's strictness for planner and critic notes; the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`; which task commits a task's code (`commit_sha`). To check in E2-S2-T3: the SDK's per-step prompt tokens and the model's context window.
- Notes for the next task (E2-S1-T2):
  - `factory.checks.fingerprints`: `error_fingerprint(text)`, `record_attempt(task_uuid, check_name, fp, db) -> count`, `attempt_count(...)`. `check_name` is at most 64 characters. A natural value is the failure's `f"{kind} {name}"`, such as `test @AC-007:unit` or `check lint`.
  - `RpiNodes.test_run` still counts in run state (`fingerprint_counts`), keyed by fingerprint only, not per check. §7.10 wants counts per task and per check.
  - Guard against double-counting when a node reruns.
  - There is no attempt-count reset yet (§7.10 step 5).

---

## 2026-11-15 · E1-S8-T1 · OpenTelemetry setup and Langfuse exporter · Done

- Commit: the commit titled "E1-S8-T1: tracing with Langfuse export and secret scrubbing"
- Files changed:
  - New: src/factory/observability/tracing.py, src/factory/db/migrations/versions/0003_trace_ids.py, tests/integration/test_tracing.py, docs/decisions/0042-tracing-and-langfuse-export.md.
  - Changed: src/factory/observability/__init__.py (exports), CLAUDE.md (layout, tracing command), docs/build-plan.md (subtasks ticked, Files extended).
  - Outside the Files list, and why (decision 0042 items 3, 4, 8):
    - src/factory/agents/runner.py, src/factory/agents/openhands_runner.py, and tests/unit/test_openhands_runner.py: tool-call spans need the session's tool calls, so `SessionResult.tool_calls` and `tool_calls_from_events` were added.
    - src/factory/rpi/nodes.py: the session span is opened through `RpiContext(tracing=)` in `run_traced`.
    - src/factory/db/models.py and migration 0003: the `trace_id` columns.
    - tests/integration/test_migrations.py: head is now 0003, and a backfill test was added.
    - tests/integration/test_e2e_smoke.py: `SmokeFactory(tracing=)` opens the run, stage, and story spans.
- Design (decision 0042):
  - A run's trace ID is its run UUID, and the run span's span ID is derived from the run ID. A resume in a new process therefore stays in one trace, and each stage span always names the run span as its parent.
  - The levels are run → stage (`traced_stage_nodes`) → story → session (`RpiContext.tracing`) → tool call (one span per `SessionResult.tool_calls` entry, at the SDK's times).
  - A session reused from its saved file gets no new span.
  - Agent notes, structured outputs, and the `finish` call's arguments never go on a span.
  - Scrubbing happens when an attribute is set and again in the exporter (`ScrubbingSpanExporter`). It removes secret-named keys (by whole words, so `input_tokens` is kept), every `SecretStr` value in the environment plus the Langfuse keys, and credential shapes such as Bearer tokens, `sk-` keys, GitHub tokens, URL passwords, and `password=`.
  - `trace_id` on `events` and `session_records` is filled from `run_id` by a column default, and older rows are backfilled exactly.
- Checks:
  - Done-when: `uv run pytest tests/integration/test_tracing.py` → `23 passed, 1 skipped in 12.83s` (the skip is the Langfuse export). With `--env-file .env`, together with the smoke tests: `36 passed in 40.87s`. That run includes `test_smoke_run_trace_is_visible_in_langfuse`: the smoke run was exported over OTLP to the local Langfuse 4.70.1, and `GET /api/public/v2/observations?traceId=<run hex>` returned exactly 20 observations (1 run, 6 stages, 1 story, 10 sessions as `AGENT`, 2 tool calls as `TOOL`) with the right parent links. None of the 6 planted secrets, the Langfuse secret key, or the agent's note text appear in the returned JSON. The `events` and `session_records` rows carry the same trace ID. Latest smoke trace: `http://localhost:3000/project/software-factory/traces/e3b1c3cbadb94af0b7e8364daaaed92e`.
  - In-memory tests: the hierarchy and parents; one trace equal to the run UUID; tool-span times from the SDK (1.5 s); secrets and notes absent; a stage opened with no run span, or under an unrelated span, still joins the run; a kill and resume give 2 run spans with the same ID (the first `ERROR`), 2 build spans, and still exactly 10 session spans; the exporter scrubs spans written straight through the tracer (attributes, events, status).
  - Runner: `tests/unit/test_openhands_runner.py` → `32 passed`. Real SDK events (`ActionEvent`, `ObservationEvent`, `UserRejectObservation`, `AgentErrorEvent`) give call order and ok, rejected, error, and none statuses; arguments are scrubbed and shortened; `finish` has empty arguments; a call whose JSON does not parse falls back to the action.
  - Migrations on PostgreSQL: `test_migrations.py` → `3 passed`. On the dev database: `alembic upgrade head` (0002 → 0003), then `check` gave "No new upgrade operations detected." The dev database is at `0003`.
  - Mutation checks (originals restored): exporter does not scrub `1 failed`; secret names matched by substring `2 failed`; stage parent taken from the context `1 failed` (after a test was added; it survived at first); run span IDs not forced `2 failed`; no tool spans `1 failed`; tool times ignored `1 failed`; story always under the run `2 failed`; random `trace_id` `1 failed`; runner drops tool calls `1 failed`; `finish` arguments kept `1 failed`; runner arguments not scrubbed `1 failed`; RPI sessions not traced `2 failed`.
  - `uv run --env-file .env pytest` → `952 passed, 9 skipped in 119.57s` (the skips are the builder-image tests). `uv run mypy src/` → `Success: no issues found in 51 source files`. `mypy --strict` on the 4 changed or new test files passes. `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` → `113 files already formatted`. Real-pack `factory check` → `READY`.
- **E1 done criteria (§12.3)**, all run this session:
  - *One smoke-pack task runs through research, plan, critique, implement, and the test runner in a container*:
    - `tests/integration/test_e2e_smoke.py` passes, and with PostgreSQL it also runs the checkpointer variant. Both tasks run all four RPI steps and the test runner.
    - The smoke run's test-runner commands go to a scripted executor, not Docker. The real container path was rebuilt and run separately: `docker build -f containers/builder/Dockerfile -t factory-builder .`, then `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run --env-file .env pytest tests/integration/test_builder_container.py` → `9 passed in 34.40s`. Those tests cover the test runner in the image, the guards as SDK hooks, the spec server, the non-root user, the read-only runtime, and no secrets in the image.
    - No run puts a real model session in the container yet: `BuilderContainerExecutor` is a stub, and the smoke run uses `FakeAgentRunner`.
  - *Its full trace appears in Langfuse*: yes, as above (20 observations read back through the API).
  - *A test killed mid-run resumes correctly*: `tests/integration/test_checkpointer.py` (PostgreSQL) → `12 passed in 8.82s`, including `test_killed_after_node_2_resumes_from_node_3`. The smoke run's kill-during-build test passes too, and so does its traced variant (no session repeated).
- Decisions: 0042. Every item was decided inside the task, so flag any that are wrong. Notable ones:
  - The trace ID is the run UUID itself.
  - The factory uses its own `TracerProvider`, not the global one.
  - Tool-call spans are built after the session returns, from the SDK's event times.
  - Test runs and bundle builds get no span, because they are not one of §7.11's levels.
- Issues found: Langfuse 4 runs in "events_only" mode, so `/api/public/traces`, `/sessions`, and v1 `/observations` return 404. Only `/api/public/v2/observations` reads traces back (decision 0042).
- Open questions:
  - Carried over: decision 0041's strictness for planner and critic notes; the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`; which task commits a task's code (`commit_sha`). To check in E2-S2-T3: the SDK's per-step prompt tokens and the model's context window.
- Notes for the next task (E2-S1-T1):
  - E1 is done.
  - `events` and `session_records` rows now have a `trace_id`, filled automatically.
  - Any new driver of the run graph should open `Tracing.run(run_id)` around each `invoke` and call `tracing.shutdown()` at exit.
  - `RpiContext(tracing=)` traces sessions.
  - When `BuilderContainerExecutor` is built, it must return `ExecutionOutcome.tool_calls`.

---

## 2026-11-15 · E1-S7-T3 · Save and pass handoff records in the RPI chain · Done

- Commit: the commit titled "E1-S7-T3: save and pass handoff records in the RPI chain"
- Owner decision (asked this session, recommended option; decision 0041 item 1): agents return `agentNotes` through the `finish` tool. Every session's `finish` schema is `{output: <role schema>, agentNotes}`, or `{agentNotes}` for the implementer. The runner splits it into `SessionResult.structured_output` and `.agent_notes`. This extended the task's Files list with `openhands_runner.py` and `test_openhands_runner.py`.
- Files changed:
  - New: src/factory/records/sink.py, tests/unit/test_record_sink.py, docs/decisions/0041-handoff-records-in-the-rpi-chain.md.
  - Changed: src/factory/rpi/nodes.py (`on_record`, `handoff_lookup`, and `snapshot` seams, `STEP_ROLES`, the git diff in session files, one record per session), src/factory/agents/openhands_runner.py (`finish_schema`, `split_finish`, `ExecutionOutcome.agent_notes`), tests/unit/test_openhands_runner.py (finish-tool tests rewritten, notes carried to `SessionResult`), tests/integration/test_e2e_smoke.py (sink and lookup wired, SMOKE-3 implementer notes, row assertions), CLAUDE.md (layout), docs/build-plan.md (subtasks ticked, Files extended).
- Checks:
  - Done-when: `uv run pytest tests/unit/test_record_sink.py tests/integration/test_e2e_smoke.py` → `27 passed, 1 skipped in 27.88s`. With `--env-file .env` (PostgreSQL checkpointer variant): `28 passed in 35.11s`.
  - The smoke run writes exactly 10 `session_records` rows, one per session, in session order, all `done` and none trimmed. SMOKE-3's implementer record has `filesChanged` `["src/tempconv/__init__.py", "src/tempconv/convert.py"]` from the git diff, `tests` `@AC-001..003` pass and `checks` lint/typecheck/build pass from the test run, and `costUsd` from the session. SMOKE-4's fake implementer claims `convert.py` too but rewrites it unchanged, so its record shows only `src/tempconv/audit.py`. All four SMOKE-4 bundles carry SMOKE-3's 6 records in order, and SMOKE-3's bundles carry none. After a kill during the build and after a rerun of the finished run, the rows are still exactly those 10.
  - Unit (`test_record_sink.py`, 16 tests): git diff of edited, added, and deleted files, with ignored files and same-text rewrites not counted, and the worktree's index untouched; a commit made in the session is reported; agent claims are ignored; a failed research session and a stopped implement session each get a record, the stopped one with its diff and cost and no tests; notes naming an unchanged file or a test that did not run, or with an unknown field, are dropped, the record is `failed`, and a `record_notes_dropped` event is written; a kill right after a record is saved resumes with no session run twice and no new row; the DB sink trims at 11 records; the lookup order is story-level, then blockers in link order, by exact ID only; bundles carry the blocker's records but not the task's own; with no sink, no snapshot is taken.
  - Runner: `uv run pytest tests/unit/test_openhands_runner.py` → `30 passed`. A probe on the installed SDK (1.62.0) showed the wrapper's tool parameters `agentNotes, message, output, summary`, a clean split, and `ValidationError` when `agentNotes` is missing.
  - Mutation checks (originals restored), on the sink, smoke, and runner tests: files taken from the agent's claim `6 failed`; checks from the claim `3 failed`; bad notes keep their status `4 failed`; no trim after save `1 failed`; lookup skips story-level records `1 failed`; lookup ignores blockers `3 failed`; bundle ignores the lookup `2 failed`; no record for a failed implement `1 failed`; implement record without tests `4 failed`; no research record `8 failed`; diff not saved in the session file `4 failed`; runner drops notes `1 failed`; implementer keeps the default finish `1 failed`.
  - `uv run --env-file .env pytest` → `925 passed, 9 skipped in 99.17s` (the skips are the builder-image tests; `FACTORY_TEST_BUILDER_IMAGE` not set). `uv run mypy src/` → `Success: no issues found in 49 source files`. `mypy --strict` on the three changed or new test files passes. `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` → `110 files already formatted`. Real-pack `factory check` → `READY`.
- Decisions: 0041. Items 2–10 were decided inside the task, so flag any that are wrong. Notable ones:
  - An implementer's record is sent after its test run and carries that run's `tests` and `checks`. Research, plan, and critique records have none.
  - Notes that fail the §7.8 check are dropped entirely (the record cannot validate with them). The record is `failed`, and routing is unchanged.
  - A bundle carries the story-level records plus each blocker's records, not the task's own earlier records.
  - The worktree is read with git (a temporary index), only when a record sink is set.
- Open questions:
  - **New (decision 0041 Open):** under §7.8 as written, a planner or critic whose notes name a task file or a test tag fails the check, because it changed nothing and ran nothing. Is that strict enough, or too strict? It can be relaxed later by checking those roles against the plan's files and test IDs.
  - Carried over: the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`. To check in E2-S2-T3: whether the SDK reports per-step prompt tokens and the model's context window.
- Notes for the next task (E1-S8-T1):
  - Every RPI session now emits `rpi_session` and, when its notes are dropped, `record_notes_dropped` events through `on_event`. Session names (`factory.records.schema.session_name`) are `<run>/<story>/<task>/<role>/<attempt>` and could serve as span names or attributes.
  - The smoke run (`tests/integration/test_e2e_smoke.py`) is the run E1-S8-T1's done-when uses. `SmokeFactory.run_task` builds the `RpiContext`, which is where a tracing seam would be wired.
  - `SessionResult.agent_notes` may contain free text written by agents. Treat it as data and keep it out of span attributes unless it is checked for secrets.

---

## 2026-11-15 · E1-S7-T2 · Record trimming for long stories · Done

- Commit: the commit titled "E1-S7-T2: session record save order and trimming"
- Files changed:
  - New: src/factory/db/migrations/versions/0002_session_record_seq.py, tests/unit/test_record_trimming.py, docs/decisions/0040-record-trimming.md.
  - Changed: src/factory/db/models.py (`seq` and its unique constraint), src/factory/records/schema.py (`SessionRecord.trimmed()`, `trimmed_record`, `TRIMMED_KEYS`), src/factory/records/store.py (`seq` on save, `seq` order, `trim_story_records`), tests/unit/test_records.py (save-order tests replace `test_same_created_at_orders_by_attempt`), CLAUDE.md (layout), docs/build-plan.md (subtasks ticked).
  - Outside the Files list, and why: `tests/unit/test_db_models.py` builds `session_records` rows directly, so it now sets `seq=1` (two lines). `tests/integration/test_migrations.py` asserted head `0001` and that `downgrade -1` dropped every table. It now checks head `0002`, the `seq` column and constraint, `downgrade -1` back to `0001`, and then `downgrade base`. It also gained a backfill test.
- Checks:
  - `uv run pytest tests/unit/test_record_trimming.py` → `13 passed in 0.77s`. With 11 records in a story, `trim_story_records` returns 9. `get_records` returns the 9 oldest trimmed and the 2 newest in full. The stored trimmed rows hold only `{commit, filesChanged}` and `{followUps}`, with `trimmed = true`. A kept follow-up naming `@AC-001` fails `SessionRecord.model_validate` but reads through `trimmed_record`. With 10 records, nothing is trimmed.
  - Save order: three records saved in one transaction with attempts 3, 1, 2 and the same `created_at` come back as 3, 1, 2. `seq` counts per story across tasks and story-level sessions, and a duplicate (`story_id`, `seq`) raises `IntegrityError`.
  - Migrations on PostgreSQL (`uv run --env-file .env pytest tests/integration/test_migrations.py` → `2 passed`). Old rows are backfilled in their old read order, including a same-second tie broken by attempt and then session. On the dev database: `alembic upgrade head` (0001 → 0002), then `check` gave "No new upgrade operations detected." `downgrade -1` went to `0001` and `upgrade head` back to `0002`. The dev database is left at `0002`.
  - Mutation checks (originals restored), on `test_records.py` + `test_record_trimming.py`: read order by `created_at` `1 failed`; `seq` not incremented `10 failed`; `seq` counted per task `3 failed`; trim keeps none `5 failed`; no 10-record threshold `1 failed`; trimmed rows read with the reference check `5 failed`; conflict check ignores trimming `1 failed`; re-trim recounts trimmed rows `1 failed`; no default check in `trimmed_record` `3 failed`; trim drops follow-ups `3 failed`.
  - `uv run --env-file .env pytest` → `907 passed, 9 skipped in 71.37s` (the skips are the builder-image tests; `FACTORY_TEST_BUILDER_IMAGE` not set). `uv run mypy src/` → `Success: no issues found in 48 source files`. `mypy --strict` on the three changed test files passes. `ruff check src/ tests/ hooks/` → `All checks passed!`. `ruff format --check` → `108 files already formatted`. Real-pack `factory check` → `READY`.
- Decisions: 0040. Items 2–7 were decided inside the task, so flag any that are wrong. Notable ones:
  - Trimming counts the whole story (all tasks and story-level sessions), and the 2 kept in full are the story's newest by `seq`.
  - `save_record` does not trim. The caller trims after saving.
  - A concurrent save to one story fails on the unique constraint and is not retried.
- Open questions:
  - Carried over: the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`. To check in E2-S2-T3: whether the SDK reports per-step prompt tokens and the model's context window.
- Notes for the next task (E1-S7-T3):
  - `database_record_sink` should call `trim_story_records(story_id, db_session)` after each `save_record`, in the same transaction (decision 0040 item 4). Nothing calls it today.
  - `save_record` flushes and returns the row ID. The caller commits. A record saved again after its row was trimmed still counts as the same (no new row, no conflict), so a rerun of a finished run stays repeat-safe.
  - `get_records` returns trimmed records with empty `tests`, `checks`, `summary`, and so on, so bundle code must not assume those fields are present.
  - The story's ID for `trim_story_records` is `stories.id`. The sink can get it by looking up the story by run and Jira key, the same way `store._resolve` does.

---

## 2026-11-15 · Context limit ends and restarts agent sessions · Plan change

- Commit: the commit titled "Plan change: context limit restarts agent sessions (decision 0039)"
- Files changed: docs/build-plan.md, docs/decisions/0039-context-limit-restart.md (new), docs/build-progress.md
- Decision (owner, 2026-11-15, decision 0039): a factory agent session whose prompt reaches `limits.context_fraction` (default 0.5) of its model's context window is ended as `stopped` and a fresh session runs the same step. It starts with the same bundle plus the ended session's handoff record, and the worktree keeps its edits. Context restarts are capped separately by `limits.context_restarts` (default 2) per step, then escalate with `STUCK-LIMIT`.
- Plan changes: new task E2-S2-T3 "Context limit: end the session and start a fresh one". E2 now has 12 tasks.
- Checks: documentation only; no code changed.
- Open questions:
  - To check in E2-S2-T3: whether the pinned OpenHands SDK reports per-step prompt tokens and the model's context window. If it does not, ask the owner where the window size comes from.
  - Answered: decision 0038 item 5. The owner confirmed that only the cost limits (`task_budget_usd`, run budget at 90%) are budget stops. Timers and the watchdog are work escalations.
  - Carried over: the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`.
- Notes for the next task (E1-S7-T2, all in one place; see decisions 0036 and 0037):
  - The task's plan entry was changed by decision 0037. Its Files list now also names `db/models.py`, migration `0002_session_record_seq.py`, `records/schema.py`, and `tests/unit/test_records.py`.
  - Build the `seq` column first: integer, not null, unique with `story_id`. `save_record` sets it to the story's highest `seq` plus 1. Then `get_records` orders by `seq` instead of `created_at`, `attempt`, `session`, and "oldest" for trimming is the lowest `seq`. The existing `test_same_created_at_orders_by_attempt` in `tests/unit/test_records.py` must change to save order.
  - Migration: `uv run alembic -c src/factory/db/alembic.ini revision --autogenerate --rev-id 0002 -m session_record_seq`, then remove the autogen comments and run `ruff format`. Keep `alembic check` clean. Existing rows have no `seq`, so the migration needs a backfill or a rule for them. With `FACTORY_TEST_DATABASE_URL` set, `uv run pytest tests/integration` tests migrations on PostgreSQL.
  - The PostgreSQL test database is set in `.env` (`FACTORY_TEST_DATABASE_URL`, database `test`). Run the opt-in tests with `uv run --env-file .env pytest tests/integration`. On 2026-11-15 this gave `39 passed, 9 skipped`; the skips were the builder-image tests, which need Docker.
  - `factory.records.store` takes an open `Session` and only flushes. `SessionRecordRow.trimmed` exists and is always `false` today.
  - `get_records` reads rows through `SessionRecord.model_validate`, which runs the §7.8 reference check. Trimmed rows must be read without it, because trimming drops `tests` while a kept `followUps` note may name a test that ran. A trimmed record keeps only `session`, `status`, `verified.commit`, `verified.filesChanged`, and `agentNotes.followUps`. Every other field has a default, so it still validates.

---

## 2026-11-15 · Handoff records for diagnosis, holdout, and retro sessions · Plan change

- Commit: the commit titled "Plan change: records for diagnosis, holdout, and retro (decision 0038)"
- Files changed: docs/build-plan.md, docs/decisions/0038-records-for-run-level-sessions.md (new), docs/decisions/0037-record-order-and-wiring.md (pointer), docs/build-progress.md
- Decision (owner, 2026-11-15, decision 0038): diagnosis of an escalation about the factory's work saves its record under the escalation's story; diagnosis of a budget stop saves none, because budgets are part of the factory itself. The holdout test writer and the retro save no handoff record (recommended, not objected to). The holdout writer is kept out so scenario details cannot reach builders (§7.9).
- Plan changes: E2-S3-T1 gains the record subtask and depends on E1-S7-T3; E4-S2-T1 gains "no record" plus a test; E4-S6-T1 gains "no record".
- Checks: documentation only; no code changed.
- Open questions:
  - To check: decision 0038 item 5 treats only the cost limits as budget stops. Timers and the watchdog count as work escalations.
  - Carried over: the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`.
- Notes for the next task (E1-S7-T2): unchanged; `session_records.story_id` stays not null, and only the `seq` migration is needed.

---

## 2026-11-15 · Handoff record order and wiring (owner's answers to E1-S7-T1) · Plan change

- Commit: the commit titled "Plan change: handoff record order and wiring (decision 0037)"
- Files changed: docs/build-plan.md, docs/decisions/0037-record-order-and-wiring.md (new), docs/decisions/0036-session-handoff-records.md (pointer), docs/build-progress.md
- Decision (owner, 2026-11-15, decision 0037): both of E1-S7-T1's new open questions are answered, and so is the carried question about which task commits a task's code.
- Plan changes (docs/build-plan.md):
  - E1-S7-T2: add a `seq` column (migration `0002`) and order records by it. Files list extended. Trimmed rows are read without the reference check.
  - New E1-S7-T3 "Save and pass handoff records in the RPI chain". E1 now has 16 tasks.
  - E3-S2-T1, E3-S2-T2, E3-S5-T1, E3-S5-T2: save their record through the sink, and depend on E1-S7-T3. E3-S4-T1 to T3: test that the record is saved.
  - E3-S4-T4: set `tasks.commit_sha` and `verified.commit`.
  - E3-S7-T2: render records into the story's progress file on the story branch. Files list extended.
- Checks: documentation only; no code changed.
- Open questions:
  - **New:** retro, holdout test writer, and diagnosis sessions are not tied to one story, but `session_records.story_id` is not null. Should they have records, and where?
  - Carried over: the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`.
- Notes for the next task (E1-S7-T2): build the `seq` column first. Then `get_records` orders by `seq`, and "oldest" for trimming is the lowest `seq`. Keep `alembic check` clean after the migration.

---

## 2026-11-15 · E1-S7-T1 · Session record write, read, and validate · Done

- Commit: 3800750
- Files changed:
  - New: src/factory/records/schema.py, src/factory/records/store.py, tests/unit/test_records.py, docs/decisions/0036-session-handoff-records.md.
  - Changed: CLAUDE.md (layout), docs/build-plan.md (subtasks ticked).
- Checks:
  - `uv run pytest tests/unit/test_records.py` → `54 passed in 0.70s`. A note naming `src/app/cache.py` that is not in `filesChanged` raises `ValidationError` ("agentNotes.summary names file 'src/app/cache.py', not in filesChanged"). A valid record round-trips through `session_records` on SQLite with foreign keys on, and `get_records` returns the identical `SessionRecord`.
  - Mutation checks (originals restored): notes check off `8 failed`; test tags unchecked `3 failed`; file suffix not at a `/` boundary `1 failed`; no task filter in lookup `1 failed`; no idempotency `2 failed`; story lookup ignores the run `1 failed`; task lookup ignores the story `1 failed`.
  - `uv run pytest` → `885 passed, 15 skipped in 64.68s`. `uv run mypy src/` → `Success: no issues found in 47 source files`; `mypy --strict tests/unit/test_records.py` passes. `ruff check src/ tests/ hooks/` → `All checks passed!`; `ruff format --check` → `106 files already formatted`. Real-pack `factory check` → `READY`.
  - PostgreSQL (JSONB) round-trip, run afterwards on 2026-11-15 once `FACTORY_TEST_DATABASE_URL` was set: a one-off script created the factory tables in the test database. On PostgreSQL with JSONB columns, the task and story-level records came back equal, saving again returned the same row, and a different record raised `RecordConflictError`. `costUsd` 0.1234567 and Unicode text were stored exactly. The tables were then dropped, leaving none. Docker was not running; this task does not need it.
- Decisions: 0036. Every item was decided inside the task, so flag any that are wrong. Notable ones:
  - Session name `<run-uuid>/<story-key>/<task-key or ->/<role>/<attempt>`.
  - The §7.8 reference check runs inside Pydantic validation (so a bad record is never saved). `unverified_references` gives the same findings without raising. Files are tokens with a known extension; tests are `@AC-xxx[:slice]` tags; a bare `@AC-xxx` covers a ran slice.
  - `commit` may be `null` (sessions with no commit).
  - The plan's `get_record` is `get_records` (a list), because a task has a record per role and attempt. There is no "latest" helper.
- Issues found:
  - `created_at` ties: SQLite has one-second resolution, and PostgreSQL's `now()` is the transaction start. Records saved together are ordered by attempt, then session name, not by save order.
- Open questions:
  - **New:** should records keep their save order with a sequence column (a migration), for E1-S7-T2's "oldest"?
  - **New:** no task yet saves a record at the end of each session, passes records into bundles, or renders them into the story's progress file in git (§7.8). Which task should own each?
  - Carried over: which task commits a task's code (`commit_sha`); the Rust toolchain in the builder image; the placeholder `app_repo`; package downloads under `network: none`.
- Notes for the next task: `factory.records.store` takes an open `Session` and only flushes. `SessionRecordRow.trimmed` exists and is still always `false`. A trimmed record (only `session`, `status`, `verified.commit`, `verified.filesChanged`, `agentNotes.followUps`) still validates as a `SessionRecord`, because every other field has a default. `get_records` reads rows through `SessionRecord.model_validate`, so the reference check runs again on read: trimming keeps `followUps` and `filesChanged`, and a follow-up naming a test that ran will fail on read once `tests` is dropped. Handle this in T2, for example by reading trimmed rows without the check. Order within one `created_at` is attempt, then session name.

---

## 2026-11-14 · E1-S6-T3 · Smoke pack and end-to-end run · Done

- Commit: 733c4a4
- Files changed:
  - New: tests/fixtures/smoke-pack/ (build-input/ 00–07, holdout/hidden-scenarios.md, factory-tests/validate_pack.py, jira/ recording, make_recording.py, smoke-factory.yaml), tests/integration/test_e2e_smoke.py, docs/decisions/0035-smoke-pack-and-e2e-run.md.
  - Changed: CLAUDE.md, docs/build-plan.md (subtasks ticked).
- Checks:
  - `uv run pytest tests/integration/test_e2e_smoke.py` → `11 passed, 1 skipped in 6.23s`. With `FACTORY_TEST_DATABASE_URL` set → `12 passed in 6.83s` (both graphs on the PostgreSQL checkpointer).
  - `factory check tests/fixtures/smoke-pack --config tests/fixtures/smoke-pack/smoke-factory.yaml --jira tests/fixtures/smoke-pack/jira` → `READY`. `validate_pack.py` on the smoke pack → `READY`.
  - The run goes through stages 0–5 on the real stage graph (it stops after `build`, and `verify_merge` is next). Both tasks reach `done`. The 10 sessions run on the expected tiers: SMOKE-3 has one revise round, and SMOKE-4 is high risk with the owner's approval. `plan_reviews`, `events`, `runs`, `stories`, and `tasks` rows are written on SQLite with foreign keys on. No real model or network call is made (both are guarded).
  - Also covered: a kill during the build resumes without repeating any session; a second run of a finished run writes nothing new; a critic `block` on SMOKE-3 keeps SMOKE-4 from starting; a broken recording stops the run at readiness.
  - Mutation checks (originals restored): no owner approval `4 failed`; no blocker ordering `1 failed`; blocked task not skipped `1 failed`; no per-task thread `1 failed`; no stop after stage 5 `3 failed`; done tasks rerun `1 failed`; readiness gate ignored `1 failed`.
  - `uv run pytest` → `831 passed, 15 skipped in 59.22s`. `uv run mypy src/` → `Success: no issues found in 45 source files`; `mypy --strict` on the new test passes. `ruff check src/ tests/ hooks/` → `All checks passed!`; `ruff format --check` → `103 files already formatted`. Real-pack `factory check` → `READY`.
- Decisions: 0035. Every item was decided inside the task, so flag any that are wrong. Notable ones:
  - The wiring for stages 0–5 lives in the test (`SmokeFactory`), because the Files list names only the fixtures and the test. The real stage-3 and stage-4 nodes are E3-S1-T1 and E3-S2.
  - Stage 4 passes through.
  - The config is named `smoke-factory.yaml`, because `factory.yaml` is git-ignored.
- Issues found:
  - On Windows, a socket guard breaks asyncio's self-pipe, so the PostgreSQL variant uses only the model-call guard.
  - In-memory SQLite needs `StaticPool`, because nodes run in worker threads under `ainvoke`.
- Open questions:
  - **New:** no task in the plan commits a task's code ("one commit per task" in §3; `commit_sha` is never set). Which task should own it?
  - Carried over: the Rust toolchain in the builder image (decision 0033), the placeholder `app_repo`, and package downloads under `network: none`.
- Notes for the next task: the smoke run is `tests/integration/test_e2e_smoke.py`. `SmokeFactory.scripts` can be replaced per test, and `make_factory(..., crash_on=N)` kills test run N once. The run ends after stage 5 with each task's chain on thread `<run-id>:<task-key>`.

## 2026-11-14 · E1-S6-T2 · RPI chain for one task with the critique gate · Done

- Commit: 78656f0
- Owner decisions (asked this session; all four recommended options), recorded in decision 0034:
  - A research note that fails the code checks is run again in a fresh session, with the problems in its bundle (`previous_note_problems`).
  - A session that ends `failed` or `stopped` without a question, or with no valid output, is run again in a fresh session.
  - Both count as tries of the step: at `attempts_per_check` tries the task escalates with `STUCK-RETRY-LIMIT`.
  - The revise cap is per planning cycle. A retry-ladder re-plan gets a fresh budget.
  - "Same fingerprint again" is counted per failure. A run's ladder level is the highest count among its failures.
- Plan change (owner-approved through the answers above): one subtask was added to E1-S6-T2 to record the retry rules for research and failed sessions. Its Files list was extended to name `rpi/reviews.py`, `spec/bundles.py`, and `checks/plan_checks.py`.
- Files changed:
  - New: src/factory/rpi/schemas.py, src/factory/rpi/nodes.py, src/factory/rpi/reviews.py, tests/unit/test_rpi_chain.py, docs/decisions/0034-rpi-chain.md.
  - Changed:
    - src/factory/graph/builder.py (`RPI_ROUTES`, `next_rpi_step`, `build_rpi_graph`, `compile_rpi_graph`).
    - src/factory/spec/bundles.py (`research(spec, note_problems)`, `plan(spec, note, previous_plan=, findings=)` → `revision`).
    - src/factory/checks/plan_checks.py (`_glob_match` renamed to `glob_match`, now public).
    - CLAUDE.md and docs/build-plan.md (subtasks ticked).
- API:
  - `RpiContext(config, index, task, runner, worktree, pack_snapshot, executor=, fingerprinter=, handoff_records=, answers=, plan_approval=, on_event=, on_verdict=)`.
  - `make_rpi_nodes(ctx)` gives one node per step. Run them with `compile_rpi_graph(nodes, checkpointer=)` and `.invoke(new_rpi_state(run, story, task), config)`.
  - The final `RpiState.status` is `done`, `escalated` (`stop_code`, `stop_reason`, `question_id`), `awaiting_approval`, or `stopped`.
  - Records: `rpi_dir/<step>-<n>.json` (bundle, model, full `SessionResult`), `tests-<label>.json`, and `revision-<round>-<source>.json`.
- Checks:
  - Done when: `uv run pytest tests/unit/test_rpi_chain.py` → `52 passed in 5.30s`. All of it runs the real LangGraph graph with `FakeAgentRunner` and a scripted container executor. Covered:
    - `pass` → implement → tests pass, with tiers moderate, moderate, strong, cheap and every note, plan, verdict, and test result saved;
    - `revise` → plan with the findings and the previous plan, and the third `revise` → `STUCK-RETRY-LIMIT`;
    - `block` → the critic's code (each of the four);
    - a structurally invalid plan → revise without a critic call, and three of them escalate with no critic call;
    - high risk (Jira `risk` or a `high_risk_paths` glob) → `awaiting_approval`; the owner's pass continues and the owner's revise re-plans;
    - ladder: A → implement again; A, A → re-plan, critique, then implement on `moderate`; A, A, A → `STUCK-RETRY-LIMIT`; A, B → implement again; baseline failures not counted;
    - bad research note, failed sessions for each role, a raised question → `STUCK-CONFLICT` with `question_id`;
    - each of the 8 nodes rerun from its checkpointed state gives the same update with no new session or container;
    - a run killed mid-test-run, and one killed after the critic's record was saved, both resume with no repeated session;
    - test containers mount the worktree read-write at `/workspace` and the snapshot read-only at `/pack`;
    - router edges, strict state, schema rejections, and `plan_reviews` rows written once on SQLite.
  - Mutation checks (originals restored, `52 passed` afterwards):
    - revise cap `>=` → `>`: `2 failed`;
    - no record reuse: `5 failed`;
    - replan tier ignored: `1 failed`;
    - structure check skipped: `2 failed`;
    - high risk ignored: `4 failed`.
  - `uv run pytest` → `820 passed, 14 skipped in 54.72s`.
  - `uv run mypy src/` → `Success: no issues found in 45 source files`. `mypy --strict` on test_rpi_chain.py and test_bundles.py also passes.
  - `ruff check src/ tests/ hooks/` → `All checks passed!`, and `ruff format --check src/` → `88 files already formatted`.
  - `uv run --env-file .env factory check` → `READY`.
- Decisions: 0034. Items 1 to 4 are the owner's. Items 5 to 14 were made inside the task; flag any that are wrong. Notable ones:
  - The chain is its own graph, and the stage graph is unchanged.
  - The ladder thresholds come from `attempts_per_check`, and the re-plan tier stays on once used.
  - The owner's `revise` does not count toward the cap, and the owner's `block` ends the task `stopped` with no stop code (E2-S4 decides).
  - Plan test IDs must match the task's exactly (no narrowing `@AC-001` to a slice).
  - Structural revises write no `plan_reviews` row.
- Issues found:
  - A test question first used `STUCK-CONFLICT` with one ID. `validate_question` rightly refuses that (it needs two), so the file was skipped and the task did not pause. Fixed in the test.
  - mypy needed `RpiNode` as a Protocol with a `state` parameter (as in `graph.nodes.Node`) for `StateGraph.add_node`.
- Open questions (carried over):
  - How does a pack's toolchain (Rust) get into the builder image? See decision 0033.
  - The local `factory.yaml` `app_repo` is still a placeholder.
  - Package downloads under `network: none` are still open.
- Notes for the next task (E1-S6-T3):
  - Call the chain from the `build` stage once per task of the story, in dependency order. Steps:
    - Prepare the workspace (`ensure_app_clone`, `snapshot_pack`, `create_worktree`).
    - Build `RpiContext(task=..., worktree=..., pack_snapshot=...)`.
    - Use one thread per task, for example `f"{run_id}:{task_key}"`.
    - Map the final `RpiState.status` onto `TaskState.status`: `awaiting_approval` → `awaiting_approval`, `escalated` → `escalated`, and `done` → `done`.
  - `FakeAgentRunner` scripts are keyed `(task_key, role, attempt)`. Each RPI step of a task needs its own scripts:
    - researcher and planner outputs follow `ResearchNote` and `ImplementationPlan`;
    - critic outputs follow `CritiqueVerdict`; one `revise` round needs 2 planner and 2 critic scripts;
    - the implementer gets `FakeSession(done(), edits=...)` with `output_schema=None`.
  - For the high-risk task, pass `plan_approval=lambda key, rnd: OwnerApproval("pass")`. Without it, the task stops at `awaiting_approval`.
  - Nobody commits the implementer's edits yet (decision 0034, "Not done here"). The smoke run may need code to commit once the tests pass, which would set `commit_sha`.
  - The smoke pack's `factory.yaml` needs a `test_runner` section, and `bundles` if design docs should be quoted. Give the run a fake executor, as in `ScriptedExecutor` in tests/unit/test_rpi_chain.py.

---

## 2026-11-14 · E1-S6-T1 · Workspace setup and test runner node · Done

- Commit: a5963b5
- Owner decisions (asked this session), recorded in decision 0033:
  - Test and check commands come from a new `factory.yaml` `test_runner` section (recommended option).
    - `test_command` contains `{name}` or `{tag}` and runs once per test ID.
    - `checks` holds lint, typecheck, and build.
    - `tests_ran_regex` (optional) makes a filter that matches no test fail.
    - `timeout_seconds` defaults to 900, and `network` to `none`.
  - `app_repo` may be `owner/repo` (GitHub HTTPS), a git URL, or an absolute local path (recommended option). An empty source gets one local empty commit on `app_default_branch`, and nothing is pushed.
  - The MVP runs only in `host` mode. `container` mode waits until after the MVP, when the factory moves to Docker. The owner asked what container mode means before choosing. `run_task_tests` refuses `container`.
- Files changed:
  - New: src/factory/graph/worktree.py, src/factory/rpi/test_runner.py, tests/unit/test_worktree.py, tests/unit/test_test_runner.py, docs/decisions/0033-workspace-and-test-runner.md.
  - Changed:
    - src/factory/config.py (`TestRunnerConfig`, `app_dir`, `pack_snapshot_dir`, `logs_dir`).
    - src/factory/agents/builder_image.py (`UID`, `GID`, `HOME`, `TMP`).
    - factory.yaml.example and the brief's §6 template (`test_runner` block with placeholders). The local factory.yaml has the tldr pack's cargo commands.
    - tests/integration/test_builder_container.py (2 new image tests), tests/unit/test_builder_image.py, CLAUDE.md, docs/build-plan.md (Files list extended, subtasks ticked).
- API:
  - `ensure_app_clone(config)`, `snapshot_pack(pack_path, config)`, `pack_sha(pack_path)`, and `create_worktree(run_id, story_id, config, summary=)`. They raise `WorkspaceError`.
  - `run_task_tests(task, config, run_id=, worktree=, pack_snapshot=, label=, executor=None, fingerprinter=stub_fingerprint)` returns a `TestRunResult` with `tests`, `checks`, `failures`, `passed`, `failure_summary()`, `to_json()`, `log_path`, and `log_relpath`.
  - Container seam: `ContainerExecutor` (`DockerExecutor`, `docker_run_args`). `filter_name(TestId)` gives the `{name}` value.
- Checks:
  - Done when: `uv run pytest tests/unit/test_worktree.py tests/unit/test_test_runner.py` → `77 passed in 12.10s`. They use real git on local bare repositories, and mocked container calls. Covered:
    - mounts: the worktree read-write at `/workspace` and the pack read-only at `/pack`, with no `/bundle`, no env, and no socket;
    - only the task's test IDs run, deduplicated, after lint, typecheck, and build;
    - the log path is `runs/run-1/logs/PROJ-2/PROJ-3.baseline.log`;
    - pass or fail per test and check, a timeout, and "no test ran" through `tests_ran_regex`;
    - repeat-safe clone, snapshot, worktree, and log, including leftover `.partial` folders, a deleted worktree folder, and a removed worktree whose branch is kept.
  - `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_builder_container.py` → `9 passed` (7 old, 2 new). The new tests run the real `DockerExecutor` with a Windows host path that contains a space:
    - `/pack` is readable and read-only, the root filesystem is read-only, the user is `builder`, and no secrets are in the environment;
    - `/workspace`, `HOME`, and `/tmp` are writable, and `@AC-001:unit` passes while `@AC-002` fails;
    - a 5 s timeout leaves no `factory-test-*` container behind.
  - Mutation checks (originals restored, `77 passed` afterwards): ignoring `tests_ran_regex` → `1 failed`. Not skipping an existing snapshot → `1 failed`.
  - Real pack (scratch workspace): `snapshot_pack` copied 11 `build-input/` files. No holdout or factory-tests files were copied, no file is writable, the snapshot's SHA equals the pack's (`1f457cf7…`), and a second call returns the same folder.
  - `uv run pytest` → `768 passed, 14 skipped`.
  - `uv run mypy src/` → `Success: no issues found in 42 source files`. The four test files pass `mypy --strict`.
  - `ruff check src/ tests/ hooks/` → `All checks passed!`, and `ruff format --check` → `87 files already formatted`.
  - `uv run --env-file .env factory check` → `READY`.
- Decisions: 0033. Items 1 to 3 are the owner's. Items 4 to 10 were made inside the task; flag any that are wrong. Notable ones:
  - Test names must contain `ac_<n>__<slice>__` (for example `ac_007__unit__`). The double underscores stop `ac_7` matching `ac_70`.
  - Each command runs in its own container, and all of them run even after a failure.
  - There is no `/bundle` mount in test containers.
  - The tmpfs mounts are `exec,nosuid`, and HOME is owned by uid and gid 10001.
  - A symbolic link in `build-input/` is refused.
- Issues found:
  - The image test showed that a plain `--tmpfs /home/builder` is root-owned (`touch: cannot touch '/home/builder/h': Permission denied`). It is now mounted with `uid=10001,gid=10001,mode=0700`. Docker's tmpfs is also `noexec` by default (confirmed: `/tmp/x: Permission denied`).
  - The template's new `test_runner` section broke a test that assumed no section. That test now removes it.
  - **The builder image has no Rust toolchain** (`command -v cargo rustc` finds nothing), so the tldr pack's cargo commands cannot run yet. This needs an owner decision before a Rust pack runs end to end. See decision 0033, Consequences.
  - The local `factory.yaml` `app_repo` is still the placeholder `<your-github-org>/tldr-rust-client`. `ensure_app_clone` refuses it: `app_repo ... is not owner/repo, a git URL, or an absolute local path`.
- Open questions:
  - How should a pack's toolchain (for example Rust) get into the builder image? Options: a per-pack image or base, or a toolchain list in `factory.yaml`.
  - Package downloads for builds with `network: none` are still open (since decision 0031).
- Notes for the next task (E1-S6-T2):
  - The workspace order is `ensure_app_clone(config)`, then `snapshot_pack(config.pack_path, config)`, then `create_worktree(run, story.key, config, summary=story.summary)`. Keep only paths in `RunState` (§7.1).
  - Baseline: `run_task_tests(..., label="baseline")`, with failures expected. After each implement: `label=f"attempt-{n}"`. Each label rewrites its own log, so a rerun node is safe.
  - Pass `result.log_relpath` to `BundleSpec.from_task(test_log_path=...)`, which is relative to `workspace_root`. Use `result.to_json()` for `verified.tests` and `verified.checks` (§7.8).
  - `Failure.fingerprint` comes from `stub_fingerprint`. E2-S1-T1 passes the real normalizer through `fingerprinter=`.
  - For graph tests, give `run_task_tests` a fake `executor=`, as in `FakeExecutor` in tests/unit/test_test_runner.py.

---

## 2026-11-14 · E1-S5-T2 · Guards inside builder container · Done

- Commit: 1560c12
- Owner decisions (asked this session, both recommended options chosen), recorded in decision 0032:
  - Blocked actions reach `events` from the SDK's own `HookExecutionEvent`s, not from files the agent could delete.
  - The network guard allows the LLM proxy host plus a new `guards.package_registries` list in factory.yaml. It defaults to pypi.org, files.pythonhosted.org, registry.npmjs.org, crates.io, index.crates.io, and static.crates.io.
- Files changed:
  - New: hooks/guard_{edit,package,network,secrets,tests_run}.py, src/factory/agents/guard_checks.py, src/factory/agents/guards.py, src/factory/observability/events.py, tests/unit/test_hooks.py, docs/decisions/0032-builder-guards.md.
  - Changed:
    - src/factory/agents/openhands_runner.py (`ExecutionOutcome.guard_blocks`, `guard_blocked` events).
    - src/factory/agents/builder_image.py (`GUARD_POLICY`; the spec server is imported lazily).
    - src/factory/config.py (`GuardsConfig`), factory.yaml.example and the local factory.yaml (`guards` section).
    - tests/unit/test_config.py, tests/integration/test_builder_container.py, hooks/README.md, CLAUDE.md, docs/build-plan.md.
  - `guard_checks.py` and `events.py` are not in the plan's Files list. The plan entry now names them.
- SDK mechanism (confirmed in the installed 1.62.0 source, table in 0032):
  - `PreToolUse` hooks get the event JSON on stdin and run with `shell=True`. Only exit code 2 (or a deny JSON) blocks.
  - The first block stops the rest. The blocked call is popped in `_ActionBatch.prepare` and never runs.
  - Each hook run is recorded as a `HookExecutionEvent` in `state.events`.
  - A hook timeout or a missing command does **not** block, so each hook command ends in `|| exit 2`.
- API:
  - `guard_hook_config()` returns a `HookConfig` with one `/regex/` matcher per guard: the terminal goes through all five; the file editors and `apply_patch` through secrets and edit; glob and grep through secrets.
  - `policy_for_role(config, role, plan_files=)` builds the policy, and `write_policy` writes it to `/bundle/guard-policy.json` (`builder_image.GUARD_POLICY`). It is read-only to the agent, and a missing policy blocks everything.
  - `run_hook` is the scripts' body. `guard_blocks_from_events` produces `ExecutionOutcome.guard_blocks`, and the runner turns each block into a `guard_blocked` event.
  - `database_event_sink(session_factory, EventContext)` is an `on_event` sink that writes the event rows.
- Checks:
  - `uv run pytest tests/unit/test_hooks.py` → `160 passed`. The tests cover:
    - each guard blocking its targets and passing allowed actions;
    - `../` escapes; symlink escapes to outside, into locked tests, and from scratch back into the workspace; `/pack/../holdout`; and a symlink to a holdout folder;
    - the five scripts run as subprocesses: exit 2 with `[guard_<name>]` deny JSON, exit 0 with no output, and exit 2 on a missing policy, a bad event, or an unknown guard;
    - the SDK's real `HookManager` and `HookEventProcessor` with `guard_hook_config()`;
    - `guard_blocked` rows in SQLite with run, story, and task.
  - `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_builder_container.py` → `7 passed` (after `docker build`). The new test runs the SDK `HookManager` inside the image, using the default commands under `/bin/sh` and real Linux symlinks. Example reasons:
    - `edit blocked: /workspace/src/domain/new.py resolves to /etc, outside the workspace`;
    - `tests/test_x.py is a locked test path`;
    - pip, curl to example.com, `cat .env`, and `uv run pytest` blocked; the plan file, `curl http://llm-proxy:4000/...`, and `ls` allowed.
  - Guard cost in the image: about 0.2 s per guard process, so 0.39 to 0.99 s per tool call.
  - Mutation checks: `realpath` replaced by `normpath` → `4 failed`. Blocks exiting 1 instead of 2 → `8 failed`. Both were restored (`160 passed`).
  - `uv run pytest` → `690 passed, 12 skipped`.
  - `uv run mypy src/` → `Success: no issues found in 40 source files`. Both test files pass `mypy --strict`.
  - `ruff check src/ tests/ hooks/` → `All checks passed!`, and `ruff format --check` is clean.
  - `uv run --env-file .env factory check` → `READY`.
- Decisions: 0032. Items 1 and 2 are the owner's. Items 3 to 10 were made inside the task; flag any that are wrong. Notable ones:
  - `cd` outside a subshell is blocked, because the terminal keeps its directory between calls.
  - Named installs are blocked even if the package is already in the lockfile.
  - Read-only roles get no workspace edits.
  - `DEFAULT_TEST_PATHS` does not include `pyproject.toml` or `package.json`.
  - Shell comments are not skipped: shlex hides text after a mid-word `#`, which bash does not.
- Issues found:
  - shlex's comment handling would have hidden `; pip install x` after `a/#x`, so comments are turned off.
  - `**` matched a "holdout" glob rule, so that rule was dropped. Holdout is never under `/workspace` or `/pack`, and the literal `holdout` path part is still blocked.
  - The `_deny` JSON let the block's `reason` overwrite the `[guard_x]` prefix. The tests caught it, and it was fixed.
- Open questions: none.
- Notes for the next task (E1-S6-T1):
  - Before each builder session, write the session's policy with `write_policy(policy_for_role(config, role, plan_files=...), <bundle dir>/guard-policy.json)`. Mount that directory read-only at `/bundle`, and pass `hook_config=guard_hook_config()` to `OpenHandsAgentRunner`.
  - Bind the runner's `on_event` to `database_event_sink(session_factory, EventContext(run, story, task))`, so `guard_blocked`, `cost_mismatch`, and other events become rows.
  - `ExecutionOutcome.guard_blocks` must survive the container-to-host result transport (stdout JSON or a file, still to be decided).
  - Keep the proxy session key out of the terminal tool's environment if possible. `sanitized_env()` strips only the SDK's own variables.
  - Read-only rootfs plus `--tmpfs` for `/tmp`: `/tmp` is the guards' default scratch dir.
  - Each terminal call costs about 1 s of guard time. If that becomes a problem, run the five checks in one process per call.

---

## 2026-11-14 · E1-S5-T1 · Builder Dockerfile · Done

- Commit: 8470d17
- Owner decisions (asked this session, both recommended options chosen):
  - The build context is the repo root: `docker build -f containers/builder/Dockerfile -t factory-builder .`. The done-when command in the plan was changed to match.
  - The runtime is root-owned and read-only to the `builder` user, instead of "install as the non-root user".
  - Both are recorded in decision 0031 and docs/build-plan.md (subtask wording, Files, Goal, Done when).
- Files changed:
  - New: containers/builder/Dockerfile.dockerignore (allow-list), hooks/README.md, src/factory/agents/builder_image.py, tests/unit/test_builder_image.py, tests/integration/test_builder_container.py, docs/decisions/0031-builder-image.md.
  - Changed: containers/builder/Dockerfile (was a stub), docs/build-plan.md, CLAUDE.md (builder image command, layout lines for `builder_image.py` and `hooks/`).
- Image:
  - Bases: `python:3.12.12-slim-trixie` and `ghcr.io/astral-sh/uv:0.9.7`, both pinned by digest.
  - Node.js comes from the NodeSource `node_24.x` apt repository, with a signed-by keyring. Also installed: git and tmux.
  - `uv sync --frozen --no-dev --no-editable` installs into `/opt/factory/.venv` as root. Hooks go to `/opt/factory/hooks`.
  - Runs as `USER builder` (uid 10001) with `WORKDIR /workspace`.
  - `/workspace`, `/pack`, `/bundle`, and `/questions` are directories, not VOLUMEs. Only `/workspace` and `/questions` belong to `builder`.
  - No ENTRYPOINT, and no secrets in the environment. Size 401,609,761 bytes.
- API: `factory.agents.builder_image` holds `IMAGE`, `WORKSPACE`, `PACK`, `BUNDLE`, `QUESTIONS`, `PYTHON` (`/opt/factory/.venv/bin/python`), `HOOKS`, and `USER`, as plain strings. `spec_server_config()` returns `spec_mcp_config("/pack", python=PYTHON, questions_dir="/questions")`.
- Checks:
  - `docker build -f containers/builder/Dockerfile -t factory-builder .` → `naming to docker.io/library/factory-builder:latest done`.
  - `docker run --rm factory-builder python --version` → `Python 3.12.12`. `node --version` → `v24.22.3`.
  - In the container:
    - `id` → `uid=10001(builder) gid=10001(builder)`, and `pwd` → `/workspace`.
    - Tools: uv 0.9.7, git 2.47.3, tmux 3.5a, npm 11.19.1.
    - Packages: `openhands-sdk 1.62.0`, `openhands-tools 1.62.0`, `mcp 2.3.0`, `factory 0.1.0`, imported from `/opt/factory/.venv/lib/python3.12/site-packages/factory/` (not editable).
    - `touch` in `/opt/factory/hooks`, in site-packages, and in `/pack` → `Permission denied`. `/workspace` and `/questions` are writable.
  - `docker image inspect` → `User=builder Workdir=/workspace Volumes=map[]`.
  - `FACTORY_TEST_BUILDER_IMAGE=factory-builder uv run pytest tests/integration/test_builder_container.py tests/unit/test_builder_image.py` → `9 passed`. The 6 image tests, all `--network none`:
    - versions; non-root `builder` in `/workspace`;
    - the installed packages match the lock;
    - the runtime, hooks, `/pack`, and `/bundle` are not writable;
    - no `DATABASE_URL`, `ANTHROPIC_API_KEY`, or `LLM_PROXY_ADMIN_KEY` in the environment;
    - the spec server runs in the container over stdio (`docker run -i`) from `spec_server_config()`. `get_rule("BR-01")` equals the host index's text for the same snapshot, and `raise_question` wrote a file to the mounted `/questions` that `read_question_file` reads back with the same escalation ID.
  - Mutation check: an image derived with `chmod -R a+w /opt/factory/hooks` → `1 failed, 5 passed` (the read-only test). The mutant image was removed afterwards.
  - On `builder-net`: `http://llm-proxy:4000/health/liveliness` → `200`, and `https://pypi.org/simple/` → `URLError` (no internet).
  - The Dockerfile with CRLF line endings (as a Windows checkout gives) builds from the same cached layers, so line endings don't matter.
  - `uv run pytest` → `523 passed, 11 skipped` (the 6 image tests skip without `FACTORY_TEST_BUILDER_IMAGE`). `uv run mypy src/` → `Success: no issues found in 37 source files`. Both test files pass `mypy --strict`. `ruff check src/ tests/` → `All checks passed!`. `ruff format --check` → `73 files already formatted`.
- Decisions: 0031. Items 1 and 2 are the owner's. Items 3 to 7 were made inside the task (pinned bases, git and tmux, directories instead of VOLUMEs, string paths, no entrypoint yet); flag any that are wrong.
- Issues found:
  - Two test files named `test_builder_image.py` (one in unit, one in integration) broke pytest collection, so the integration one was renamed `test_builder_container.py`.
  - §7.17 allows builder egress to "the package registries", but `builder-net` is internal and has no such route. This is left for the task that needs package installs.
- Open questions: none for this task. The package-registry egress above is noted in decision 0031 as a Consequence.
- Notes for the next task (E1-S5-T2):
  - Put the guards in `hooks/`. The image copies them to `/opt/factory/hooks`, root-owned and read-only. Hook commands should be `/opt/factory/.venv/bin/python /opt/factory/hooks/<guard>.py`. Only exit code 2 blocks, so exit 2 on any internal error (decision 0003).
  - Rebuild the image after changing `hooks/` or `src/`, then run the image test with `FACTORY_TEST_BUILDER_IMAGE=factory-builder`.
  - Path guards resolve against `builder_image.WORKSPACE`.
  - E1-S6-T1 should run the container with `--read-only` plus `--tmpfs` for `HOME` and `/tmp` (OpenHands and tmux write there) and the four mounts.

---

## 2026-11-14 · E1-S4-T1 · Context bundle builder · Done

- Commit: e66e16f (this entry was written in the next session; see "Issues found")
- Files changed:
  - New: src/factory/spec/bundles.py, tests/unit/test_bundles.py, docs/decisions/0030-context-bundle-contents.md.
  - Changed: src/factory/config.py (`bundles` block), src/factory/spec/index.py, factory.yaml.example, docs/factory-brief.md (§6 template gains the empty `bundles` block; §7.5 gains one sentence pointing at decision 0030), CLAUDE.md (layout line), docs/build-plan.md (subtasks ticked). The local, git-ignored `factory.yaml` sets the tldr pack's `bundles` entries.
- API:
  - `BundleSpec` (`from_task(task, test_log_path=, handoff_records=)`).
  - `BundleBuilder(config, index, run_id, answers=)` with `research(spec)`, `plan(spec, note)`, `critique(spec, plan)`, and `implement(spec, plan, findings)`, each returning the written path `config.bundles_dir(run, story) / "<task>.<step>.json"`. Also `base(spec)` and `bundle_path(spec, Step)`.
  - `BundleError.problems`. `NOTE_IDS_KEY = "ids"` and `NOTE_SECTIONS_KEY = "sections"` are the research-note citation keys. Every bundle starts with `"schema": "factory-bundle/1"`.
  - Research and plan bundles carry `questions`, each with `"answer"` from `answers` (an escalation ID mapped to the answer text) or `null`.
- Checks (re-run in the next session, at HEAD da94651):
  - `uv run pytest tests/unit/test_bundles.py` → `47 passed in 2.35s`.
  - `uv run pytest` → `520 passed, 5 skipped` (the 5 skipped need `FACTORY_TEST_DATABASE_URL`).
  - `uv run mypy src/` → `Success: no issues found in 36 source files`. `mypy --strict tests/unit/test_bundles.py` → `Success`.
  - `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `70 files already formatted`.
  - `uv run --env-file .env factory check` → `READY`.
  - Real pack (scratch script, `workspace_root` in the scratchpad): research and critique bundles were built for all 21 tasks of the recording. For every task, each linked AC/BR text equals `index.get_by_id(...).text` (0 mismatches), and no unlinked ID is quoted (0). No bundle contains the workspace's absolute path or `holdout/`. No critique bundle has `research_note`. The largest bundle was 6646 bytes. Example path: `runs/RUN-1/bundles/TLDR-2/TLDR-3.research.json`.
  - The done-when items (linked texts verbatim, others excluded, cited IDs resolved in the plan bundle, no research notes in critique, test log included, path returned) are covered by the unit tests named after them in test_bundles.py.
- Decisions: 0030. The owner chose items 1 and 2: design docs and engineering rules come from `factory.yaml` `bundles`, and a design section is included only if it names a task file or linked ID. Items 3 to 9 were made inside the task; flag any that are wrong.
- Issues found:
  - The previous session committed the code (e66e16f) and a progress commit (da94651) that changed only the E1 count to 7 of 15, so this entry and the "Next task" line were missing. The next session found the mismatch at session start (§13.3 step 2) and, with the owner's approval, re-ran the checks and wrote this entry.
- Open questions: none.
- Notes for the next task (E1-S5-T1):
  - The builder mounts `/bundle` read-only. It holds one step's bundle file, which is `config.bundles_dir(run, story) / "<task>.<step>.json"` on the host.
  - Bundle paths are relative: task files to the app root (`/workspace` in the container), spec files to `build-input/` (`/pack/build-input/`), and the test log to `workspace_root`.
  - Mount `/questions` from `questions_dir(config.rpi_dir(run, story, task))` (decision 0029).

---

## 2026-11-14 · E1-S3-T2 follow-up · raise_question writes question files (owner chose option b) · Plan change

- Commit: 88f22e8
- Reason: the open question in the E1-S3-T2 entry below. The builder container has no route to PostgreSQL (§8). The owner chose option (b), files in the run directory imported by the factory, "as those questions will give research agent in the RPI cycle direction".
- Files changed:
  - New: docs/decisions/0029-raise-question-via-question-files.md.
  - Changed: src/factory/escalation/questions.py, src/factory/spec/mcp_server.py, tests/unit/test_mcp_server.py, CLAUDE.md, docs/decisions/0028 (status line: item 6 superseded), docs/build-plan.md.
- API (replaces the `--run-id` / `context=` / `env=` wiring from the entry below):
  - Container side: `python -m factory.spec.mcp_server --pack /pack --questions-dir /questions`, which `spec_mcp_config(pack, python=, questions_dir=)` produces. `raise_question` writes `<escalation-id>.json` (keys `escalation_id`, `code`, `ids`, `question`, `options`; temporary name, then rename) and returns the same stop signal, whose `escalation_id` is the file's ID.
  - Factory side: `import_questions(questions_dir(config.rpi_dir(run, story, task)), session_factory, QuestionContext(...), is_known_id) -> ImportResult(imported, already_imported, invalid)`. It re-checks each file (name equals the inner UUID, exact keys, `validate_question`, IDs known) and takes run, story, and task from the factory, never from the file. The row ID is the file ID, so importing twice adds nothing. Invalid files are reported and left in place.
- Plan changes (docs/build-plan.md):
  - E1-S5-T1: a fourth builder mount, `/questions` read-write (the task's questions dir; amends §7.13's three mounts), and the spec server launched with `questions_dir="/questions"` and no `DATABASE_URL` in the container.
  - E2-S1-T2: run `import_questions` after every session. An imported row stops the task with its code; an invalid question file means STUCK-SAFETY.
  - E1-S4-T1: research and plan bundles include the task's earlier questions, plus answers once recorded. A new subtask and a unit-test item.
- Checks:
  - `uv run pytest tests/unit/test_mcp_server.py` → `50 passed in 14.96s`. New tests cover:
    - the exact file contents, and a stop-signal ID equal to the file name;
    - import fields and context, the row ID equal to the file ID, and a second import adding nothing;
    - eight tampered-file cases imported as nothing (bad name, bad JSON, non-object, extra key, ID mismatch, factory-only code, string ids, unknown ID);
    - `.tmp` files ignored, and a missing directory importing nothing;
    - stdio server, then import, end to end.
  - Mutation check: with the ID-match check, the already-imported check, and the known-ID check removed, `3 failed, 47 passed`. Restored → `50 passed`.
  - Real PostgreSQL (scratch, real pack, stdio): the config had no `env`. `raise_question` wrote `255bdc29-....json`. Import 1 imported that ID with no invalid files, and import 2 imported nothing (`already 1`). The row read back as `escalation STUCK-MISSING-INFO open ['BR-01'] ['a', 'b']` with the right task. The demo rows were deleted (`0 escalations, 0 runs`).
  - `uv run pytest` → `473 passed, 5 skipped`. `uv run mypy src/` → `Success: no issues found in 35 source files`. The test file passes `mypy --strict`. `ruff check` → `All checks passed!`. `ruff format --check` → `68 files already formatted`.
- Decisions: 0029.
- Issues found: none.
- Open questions: none.
- Notes for the next task (E1-S4-T1): read the task's question files with `read_question_file(path)` for every `*.json` in `questions_dir(config.rpi_dir(...))`, and skip files that fail. Answers are not recorded yet (E2); leave room for an answer field in the bundle.

---

## 2026-11-14 · E1-S3-T2 · MCP server: get_section, search_spec, raise_question · Done

- Commit: 3411f1a
- Files changed:
  - New: src/factory/escalation/questions.py, docs/decisions/0028-spec-tools-and-raise-question.md.
  - Changed: src/factory/spec/mcp_server.py, tests/unit/test_mcp_server.py, CLAUDE.md (layout lines for `spec/` and `escalation/`), docs/build-plan.md (subtasks ticked).
- API:
  - `get_section(file, heading)` returns `{"file", "heading" (normalised), "text"}` with the index's exact text. An unknown or ambiguous section returns `{"error": ...}`.
  - `search_spec(query)` returns `{"query", "matches": [{"id", "file", "heading"}]}`. `id` is `null` for a section without an ID, and no text is ever included.
  - `raise_question(code, ids, question, options)` returns `{"stop": true, "escalation_id", "stop_code", "message"}` (`STOP_KEY = "stop"`) after writing an open `escalations` row (`kind=escalation`). Invalid arguments return `{"error": ...}` and write nothing.
  - `create_spec_server(index, recorder=None)`. `factory.escalation.questions` provides `validate_question`, `record_question(session_factory, QuestionContext, Question)`, `database_recorder(...)`, and `QUESTION_STOP_CODES`.
  - `main`: `--run-id`, `--story-id`, `--task-id` (story or task without run is an argparse error). `spec_mcp_config(..., context=, env=)`.
- Checks:
  - `uv run pytest tests/unit/test_mcp_server.py` → `37 passed in 14.05s` (was 16). New tests cover:
    - `search_spec("balance")` on the fixture returns exactly 5 `{id, file, heading}` matches. The fixture text does not appear in either the structured result or the text block.
    - `get_section` with a messy heading (`"  Account \t  balance  "`) equals the exact call. Unknown and ambiguous sections return errors.
    - `raise_question` writes one row with run, story, task, code, ids, question, and options, and its `escalation_id` matches the row. Seven invalid cases write no row.
    - One stdio end-to-end test writes to a SQLite file database through `spec_mcp_config(context=, env={"DATABASE_URL": ...})`.
  - Mutation check: search adding `text`, the ID check skipped, and `record_question` without `session.begin()` (no commit) together gave `5 failed, 32 passed`. Restored → `37 passed`.
  - Done-when on real PostgreSQL 17 (local `factory` database; scratch script, real pack over stdio):
    - tools `['get_criteria', 'get_rule', 'get_section', 'raise_question', 'search_spec']`.
    - `search_spec("cache")` gave 61 matches with keys `['file', 'heading', 'id']` only.
    - `raise_question` (`STUCK-MISSING-INFO`, `["BR-01"]`) returned `{"stop": true, "escalation_id": "c7b53771-...", ...}`, and the row read back as `escalation STUCK-MISSING-INFO open ['BR-01'] ['a', 'b']` with the right task.
    - The demo rows were deleted afterwards (`0 escalations, 0 runs` left).
    - `get_section("02-business-rules.md", "   Network  ")` returned 991 chars, an exact substring of the file.
    - The real pack has no "balance", so the `search_spec("balance")` done-when is shown on the unit fixture.
  - `uv run pytest` → `460 passed, 5 skipped` (up from 439).
  - `uv run mypy src/` (strict) → `Success: no issues found in 35 source files`. The test file passes `mypy --strict`.
  - `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `68 files already formatted`.
- Decisions: 0028 (flag if wrong):
  - Agents may raise `STUCK-MISSING-INFO`, `STUCK-CONFLICT`, `STUCK-POLICY`, and `STUCK-SAFETY`. The other codes are detected in code.
  - `STUCK-CONFLICT` needs at least 2 IDs, and every cited ID must exist in the index.
  - `search_spec` leaves out line numbers. A parent section matches along with the entries inside it.
  - With no recorder, `raise_question` returns an error instead of being hidden.
- Issues found:
  - The local `factory` database had no migrations applied, so it was upgraded to head (`Running upgrade -> 0001`) and is left at head.
  - A stdio MCP server inherits only `mcp.client.stdio.DEFAULT_INHERITED_ENV_VARS`, so `DATABASE_URL` must be passed in `env`.
- Open questions:
  - (For E1-S5, recorded in decision 0028.) §8 gives the builder container no route to PostgreSQL, so `database_recorder` cannot run inside it. The options:
    - (a) serve the spec MCP server from the factory process over the internal network (`mcp_config` `url`);
    - (b) record questions to a file in the run directory, which the factory imports after the session;
    - (c) open the database to the builder network (not recommended).
  - Passing `DATABASE_URL` in `mcp_config.env` would also put a credential in OpenHands' persisted state. Not a blocker for this task.
- Notes for the next task (E1-S4-T1):
  - Bundles quote spec text by ID through `SpecIndex.get_by_id(...).text` and by section through `SpecIndex.get_section(file, heading)`, the same text the MCP tools return.
  - E2's escalation handling should look for open `escalations` rows (or `STOP_KEY` in a session's tool results) to pause the task. `raise_question` does not change task status.

---

## 2026-11-14 · E1-S3-T1 · MCP server: get_rule and get_criteria · Done

- Commit: 82386b9
- Files changed:
  - New: src/factory/spec/mcp_server.py, tests/unit/test_mcp_server.py, docs/decisions/0027-mcp-sdk-api.md.
  - Changed: CLAUDE.md (layout line for `src/factory/spec/`), docs/build-plan.md (subtasks ticked).
- API:
  - `create_spec_server(index) -> MCPServer` (from `mcp.server.mcpserver`; MCP 2.x has no `FastMCP`). Tools `get_rule(id)` and `get_criteria(id)`.
  - A found ID returns `{"id", "text", "file", "section_heading", "linked_ids"}` with the index's exact text. An unknown ID returns `{"error": "ID not found: BR-99"}` as a normal result (`is_error` false).
  - `lookup(index, ident, prefix)`: the pure handler both tools use.
  - `python -m factory.spec.mcp_server --pack <dir>` builds the index and serves stdio. `spec_mcp_config(pack_path, python=sys.executable)` returns `{"spec": {"command": python, "args": ["-m", "factory.spec.mcp_server", "--pack", <pack>]}}` for `OpenHandsAgentRunner(mcp_config=...)`.
- Checks:
  - `uv run pytest tests/unit/test_mcp_server.py` → `16 passed in 9.42s`. Tools are called through the MCP SDK's in-process `Client`, and one test launches the server over stdio from `spec_mcp_config`.
  - Done-when on the real pack (scratch run): `get_rule("BR-01")` returns `file: 02-business-rules.md`, and its text is an exact substring of that file (`True`, 141 chars). `get_rule("BR-99")` returns `{"error": "ID not found: BR-99"}`.
  - OpenHands probe (real pack, `create_mcp_tools` over stdio): tools `['get_rule', 'get_criteria']`. Through the tool executor, BR-01 gives `is_error=False` with JSON text `{"id": "BR-01", "text": "**BR-01** One or more positional words ...`, and BR-99 gives `{"error": "ID not found: BR-99"}`.
  - Mutation check: with the not-found branch changed to re-raise, `4 failed, 12 passed`. Restored → `16 passed`.
  - `uv run pytest` → `439 passed, 5 skipped` (up from 423).
  - `uv run mypy src/` (strict) → `Success: no issues found in 34 source files`. The test file also passes `mypy --strict`.
  - `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `67 files already formatted`.
- Decisions: 0027 (flag if wrong):
  - `get_rule` serves only `BR-` IDs and `get_criteria` only `AC-` IDs. The wrong tool returns an error naming the right one, for example `"AC-001 is an acceptance criterion, not a rule; use get_criteria"`.
  - Lowercase IDs are not normalised (`br-01` is not found). Surrounding whitespace is stripped.
  - The server runs over stdio inside the agent's container, so it needs no network.
- Issues found:
  - OpenHands passes only the text blocks of an MCP result to the model and drops `structured_content`. MCP's `dict` return already adds a JSON text block, so nothing extra was needed, but later tools must keep returning JSON-serialisable dicts.
- Open questions: none
- Notes for the next task (E1-S3-T2):
  - Add tools in `create_spec_server` with `server.add_tool(fn, name=, description=)`. The input schema comes from the function signature. Return `dict[str, Any]`, or the text block will not be JSON.
  - `SpecIndex.search(query)` already returns `SearchHit(id, file, section_heading, line)` with no text, and `SpecIndex.get_section(file, heading)` normalises the heading and raises `SpecLookupError` (unknown or ambiguous). Catch it and return `{"error": ...}` the same way.
  - An exception in a tool becomes `is_error=True` with `str(exc)` as text and never reaches the client as an exception.
  - `raise_question` needs a database session. `create_spec_server(index)` takes only the index today, so add a parameter (for example a session factory) and pass it from `main()`.
  - E1-S5-T1: the builder image must install the `factory` package and `mcp` so `python -m factory.spec.mcp_server --pack /pack` runs there.

---

## 2026-11-14 · E1-S2-T2 · OpenHandsAgentRunner and proxy session keys · Done

- Commit: 9701df2
- Files changed:
  - New: src/factory/agents/openhands_runner.py, src/factory/agents/proxy_keys.py, tests/unit/fake_proxy.py, tests/unit/test_proxy_keys.py, tests/unit/test_openhands_runner.py, docs/decisions/0026-openhands-sdk-api.md.
  - Changed: src/factory/agents/runner.py (`SessionResult.proxy_cost_usd`), CLAUDE.md (layout line), docs/decisions/0003 (status points to 0026), docs/build-plan.md (subtasks ticked).
- API:
  - `ProxyAdminClient(base_url, admin_key)`: `issue_session_key(session, budget_usd, models, ttl_minutes)`, `revoke_session_key(key)`, `key_spend(key)` (by SHA-256), and `session_key(...)`, a context manager that always revokes. It retries 3 times with backoff, then raises `ProxyUnavailableError` (`STUCK-PERMISSION`).
  - `OpenHandsAgentRunner(config, run_id, proxy, executor, budget, on_event=, prompts_dir=, mcp_config=, hook_config=, timeout_seconds=)` satisfies `AgentRunner`. Each session gets its own key: only the tier model, spend limit min(task, run remaining), TTL `session_key_ttl_minutes`.
  - `SessionExecutor` seam: `InProcessExecutor(proxy_base_url, workspace)` runs the SDK conversation, and `BuilderContainerExecutor` is a `NotImplementedError` stub.
  - Events (via `on_event(kind, message, data)`): `cost_mismatch`, `session_timeout`, `session_key_revoke_failed`, `proxy_spend_unavailable`.
- Checks:
  - SDK probes (offline, scratchpad scripts):
    - For all three tier models, `litellm_proxy/<model>` gives request options `{'max_completion_tokens': 128000, 'reasoning_effort': <effort>}` and `is_caching_prompt_active: True`.
    - `FinishTool` with `response_schema` returns `structured: {'verdict': 'approve', 'reasons': ['AC-001']}`, and a missing field raises `ValidationError`.
  - Route evidence: a container on `builder-net` with `-p 127.0.0.1:38999:8000` shows no `docker port` mapping and `curl` exits 7. Internal networks publish no ports, so the SDK Docker workspace is unreachable there.
  - Proxy `/openapi.json` (1.108.8) field shapes match decision 0017.
  - `uv run pytest tests/unit/test_proxy_keys.py` → `24 passed in 3.74s`. These tests run against a local HTTP fake of the admin API. They cover the spend limit and model allow-list, and revoke on success, on a failed session, when the executor raises, and on timeout.
  - `uv run pytest tests/unit/test_openhands_runner.py` → `28 passed`. The tests check that the LLM `base_url` is the proxy and its `api_key` is the session key, that a non-proxy executor URL is rejected, and that the finish tool carries the schema. They also cover the status map, SDK versus computed cost, and the mismatch event.
  - Mutation check: with the revoke in `session_key`'s `finally` replaced by `pass`, `8 failed, 16 passed`. The code was then restored (`24 passed`).
  - `uv run pytest` → `423 passed, 5 skipped` (up from 371).
  - `uv run mypy src/` (strict) → `Success: no issues found in 33 source files`. The three test files also pass `mypy --strict`.
  - `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `65 files already formatted`.
  - Importing `factory.agents.openhands_runner` works, and `openhands.sdk` is not loaded at import.
- Decisions: 0026 (flag if wrong):
  - Agents run inside our builder container, not through the SDK Docker workspace. So E1-S5-T1 bases its image on `python:3.12-slim` and installs `openhands-sdk`.
  - A session key allows only that session's tier model.
  - A failed revoke is logged, not raised. The key's TTL is the backstop.
  - Custom per-token prices are not set on the `LLM`, so an unpriced call can be detected and the session falls back to computed cost.
- Issues found:
  - The SDK's `@observe` decorator makes mypy type `send_message` and `run` as `Never`, so the runner calls them through `Any`.
  - Building an SDK `LLM` asks `<base_url>/v1/model/info`. Tests point it at the fake proxy so they never reach the real one.
- Open questions: none blocking. Two things to confirm on the first live session (in 0026): how the proxy maps `reasoning_effort` to Claude's effort, and whether `/key/info` spend lags because LiteLLM writes spend in batches.
- Notes for the next task (E1-S3-T1):
  - The spec MCP server will be passed to agents as `OpenHandsAgentRunner(mcp_config={"spec": {"command": ..., "args": [...]}})`, which becomes `Agent(mcp_config=...)`. Inside the builder container, the server must run in that container or be reachable on `builder-net`. 0026 lists the confirmed MCP config shape.
  - Role schemas for structured output must not use the field names `message`, `kind`, `security_risk`, `structured_output` or `summary` (reserved by the SDK).
  - Each role's prompt goes in `src/factory/agents/prompts/<role>.md`. The runner raises `NotImplementedError` until that file exists.

---

## 2026-11-14 · E1-S2-T1 · AgentRunner interface and FakeAgentRunner · Done

- Commit: 2017551
- Files changed:
  - New: src/factory/agents/runner.py, src/factory/agents/fake_runner.py, tests/unit/test_fake_runner.py, docs/decisions/0025-agent-runner-interface.md.
  - Changed: CLAUDE.md (layout line), docs/build-plan.md (subtasks ticked).
- API:
  - `AgentRunner.run_session(role, context_bundle_path, task_id, model, output_schema) -> SessionResult` (synchronous).
  - `ModelSpec.for_role(config, role, replan=False)`: tier name plus model, effort, max_turns, price_per_mtok.
  - `SessionResult`: status, files_changed, checks, cost_usd, cost_method, input_tokens, output_tokens, model, structured_output (validated JSON), agent_notes (JSON). It holds only plain JSON values.
  - `FakeAgentRunner(scripts, workdir=None)`: scripts keyed by `(task_id, Role, attempt)` with values `SessionResult` or `FakeSession(result, edits)`. It also exposes `calls` and `unused_scripts()`.
  - Errors: `ScriptMissingError` (a `ScriptError` and a `LookupError`), and `ScriptError` for structured output that does not match the schema and for edits outside `workdir`.
- Checks:
  - `uv run pytest tests/unit/test_fake_runner.py` → `24 passed in 0.96s`.
  - Mutation check: with a missing script made to return a default result, `test_unscripted_session_raises` and `test_attempt_past_script_raises` fail (`2 failed, 22 passed`). The code was then restored (`24 passed`).
  - `uv run pytest` → `371 passed, 5 skipped` (up from 347).
  - `uv run mypy src/` (strict) → `Success: no issues found in 31 source files`. The test file also passes strict mypy.
  - `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `60 files already formatted`.
- Decisions: 0025 (flag if wrong):
  - The fake numbers attempts itself, per `(task_id, role)`, starting at 1. A new fake instance starts again at 1.
  - `agent_notes` stays a plain dict until E1-S7-T1 adds its Pydantic model.
  - Script mistakes raise instead of returning a result. A bad agent output is simulated with a `failed` result.
- Issues found: none
- Open questions: none
- Notes for the next task (E1-S2-T2):
  - `OpenHandsAgentRunner` must satisfy `AgentRunner` in `factory.agents.runner`.
  - It should return `structured_output` as `schema.model_validate(...).model_dump(mode="json")`, or `None` on failure.
  - It should set `cost_method=CostMethod.COMPUTED` when the SDK reports no cost, computing the cost from `ModelSpec.price_per_mtok` (USD per million tokens).
  - `ModelSpec.tier` is the tier name, for the `costs` row and the session key's model allow-list.

---

## 2026-11-14 · E1-S1-T2 · PostgreSQL checkpointer and resume · Done

- Commit: 55013a3
- Files changed:
  - New: src/factory/graph/checkpointer.py, tests/integration/test_checkpointer.py, tests/integration/checkpoint_worker.py (child process for the kill test), docs/decisions/0024-checkpointer-api.md.
  - Changed: src/factory/graph/builder.py (optional `nodes` mapping on `build_graph`/`compile_graph`), CLAUDE.md (command note, layout line), docs/build-plan.md (subtasks ticked).
- API:
  - `open_checkpointer(url=None)` is an async context manager. It defaults to `DATABASE_URL` and calls `setup()` on every open.
  - `run_graph(graph, run_id)` starts, resumes, or no-ops a run. `saved_state(graph, run_id)` gives the last saved state.
  - `run_config(run_id)` uses the run ID as `thread_id`. `checkpoint_conninfo(url)` strips `+psycopg`.
  - `run_async(coro)` runs a coroutine on a `SelectorEventLoop`.
- Checks:
  - `FACTORY_TEST_DATABASE_URL=postgresql+psycopg://factory:factory@localhost:5432/factory uv run pytest tests/integration/test_checkpointer.py` → `12 passed in 8.92s`.
  - The kill test: a worker process blocks inside node 3 (`jira_import`) and is killed hard (`Popen.kill`). The last checkpoint is `stage=spec_index` with `next=('jira_import',)`. A new process then runs `jira_import` … `close`, and nodes 0 to 2 are not rerun. The end state equals that of an uninterrupted run.
  - Mutation check: with `run_graph` changed to always start fresh, the kill test and the no-op test both fail. The code was then restored.
  - Same URL, `uv run pytest tests/integration` → `27 passed` (migration test included, with the checkpoint tables present).
  - `uv run pytest` → `347 passed, 5 skipped` (the 4 checkpointer DB tests and the migration test are opt-in), up from 339.
  - `uv run mypy src/` (strict) → `Success: no issues found in 29 source files`. `ruff check src/ tests/` → `All checks passed!`. `ruff format --check src/ tests/` → `57 files already formatted`.
  - `alembic upgrade head` → `alembic check` → `No new upgrade operations detected.` (checkpoint tables are ignored) → `downgrade -1`.
- Decisions: 0024 (flag if wrong):
  - The checkpoint tables live in the factory database. They are made by `setup()`, not by Alembic.
  - `durability="sync"`: each node's checkpoint is committed before the next node starts. LangGraph's default is to save in the background.
  - A finished run (including `stopped`) is a no-op for `run_graph`. Continuing after an escalation is E2's work.
- Issues found:
  - psycopg's async mode raises `InterfaceError` on Windows' default `ProactorEventLoop`, so `run_async` was added. A first probe on the default loop hung, with no output, until it was stopped. The cause was not investigated.
- Local state: the owner's `factory` database now holds the four empty `checkpoint*` tables (0 rows after the tests). The factory tables are still migrated down, as before.
- Open questions: none
- Notes for the next task (E1-S2-T1):
  - Not related to the checkpointer. Later graph tests that need durable runs should use `compile_graph(saver, nodes)` inside `run_async(...)` with `open_checkpointer(...)`.
  - Node callables passed in `nodes` must match the `Node` protocol: a parameter named `state`, returning the update dict.

---

## 2026-11-14 · E1-S1-T1 · Graph state and skeleton nodes · Done

- Commit: 4d5bbc2
- Files changed:
  - New: src/factory/graph/{state,nodes,builder}.py, tests/unit/test_graph_state.py, docs/decisions/0023-graph-state-and-routing.md.
  - Changed: docs/build-plan.md (subtasks ticked), CLAUDE.md (layout line for `graph/`).
- Checks:
  - `uv run pytest tests/unit/test_graph_state.py` → `97 passed in 1.09s`
  - `uv run pytest` → `339 passed, 1 skipped` (PostgreSQL opt-in), up from 242
  - `uv run mypy src/` (strict) → `Success: no issues found in 28 source files`
  - `uv run ruff check src/ tests/` → `All checks passed!`; `ruff format --check` → `54 files already formatted`
  - Graph compiles; channels: `stories`, `tasks`, `escalations` are `BinaryOperatorAggregate`, the rest `LastValue`; a `running` run visits all 11 stages in order and ends at `close`.
- Decisions: 0023 (flag if wrong):
  - `RunState` is a `TypedDict` of plain JSON values (no Pydantic models or enum members in state), so checkpoints need no serializer allow-list. `validate_run_state()` checks types with a strict Pydantic `TypeAdapter`.
  - Status words reuse the `factory.db.models` enum values as `Literal`s; a test keeps them equal.
  - `stories`, `tasks`, `escalations` are dicts keyed by Jira key / escalation ID with a merge-by-key reducer.
  - Eleven nodes (stages 0 to 10; the plan's "ten" is read as 0-10). Stubs return only `{"stage": <name>}`.
  - Routing: status `stopped`/`failed`/`done` → END; `reopened` non-empty after `staging` or `evidence_gate` → `build`; else next stage; `close` → END.
- Issues found: none
- Open questions: none
- Notes for the next task (E1-S1-T2):
  - `compile_graph(checkpointer=...)` takes any `langgraph.types.Checkpointer`; use the run ID as `thread_id` in `config={"configurable": {"thread_id": ...}}`.
  - `new_run_state(run_id)` builds the start state. Stub nodes are pure and idempotent, so a kill-and-resume test can count node entries via `graph.stream(..., stream_mode="updates")`.
  - Real nodes will replace entries in `factory.graph.nodes.NODES`; node callables must name their parameter `state` (LangGraph's `_Node` protocol) or strict mypy rejects them.

---

## 2026-11-14 · E0-S7-T3 · Generate the Jira recording for the input pack · Done

- Commit: bf3fe87
- Files changed:
  - New: docs/decisions/0022-tldr-jira-recording.md.
  - Changed: docs/build-plan.md (subtasks ticked), CLAUDE.md (real-pack check command).
  - Local only (git-ignored, not committed):
    - `examples/tldr-py-to-rust-jira/`: `recording.json`, `field.json`, `issueLinkType.json`, `search-jql-page-1.json`.
    - The generator, `examples/tldr-py-to-rust-jira.gen.py`.
    - `factory.yaml`, made from the template: `pack_path`, `source_repo`, `jira.recording_dir`, `jira.project_key: TLDR`, and the five `allowed_root_files` from the manifest. `app_repo` and `escalation.owner` are still placeholders.
- Plan (decision 0022):
  - Project TLDR has 4 epics, 10 stories, 21 tasks, and 25 `Blocks` links on one search page.
  - All 49 ACs are each in exactly one story. All 31 BRs are cited.
  - Risk: 16 low, 3 medium, 2 high. The high ones are TLDR-11 (TLS verification) and TLDR-30 (zip extraction). The decision records the reason for each risk and the SHA-256 of each file.
- Choices (decision 0022, flag if wrong):
  - Layers are `infra`, `core`, and `cli`.
  - The module task carries `@AC-xxx:unit` and the wiring task carries the plain `@AC-xxx` tag.
  - BR-27, which no AC cites, is on the bundle tasks.
  - The 12 tasks that edit `src/cli.rs` form one dependency path.
- Checks:
  - `uv run --env-file .env factory check examples/tldr-py-to-rust/tldr-py-to-rust --config factory.yaml --jira examples/tldr-py-to-rust-jira` → `READY`, exit 0, with no drift findings. Plain `uv run --env-file .env factory check`, using the config defaults, gives the same result.
  - The loader reports epics 4, stories 10, tasks 21, ACs 49, none in more than one story, and a largest task of 8 files.
  - Sanity: on a scratch copy with AC-049 removed from TLDR-32, the check prints `STUCK-MISSING-INFO AC-049: no task in the plan covers it`.
  - `uv run pytest` → 242 passed, 1 skipped (PostgreSQL opt-in), unchanged.
- Issues found: pack observations, recorded in decision 0022 and not fixed, because the pack is input:
  - The manifest says BR-01 to BR-30, but BR-31 exists.
  - `ctrlc` is used by `06` but is not in its dependency list, so TLDR-5 should escalate under autonomy rule 3.
  - The release plan edits `CHANGELOG.md` and `docs/man/tldr.1`, which are outside the roots and `allowed_root_files`.
  - `fetch_page` has a return type that does not match its 404 behaviour.
- Open questions: none for E0. The `CHANGELOG.md` and man-page roots need an owner answer before E5 release work.
- Notes for the next task (E1-S1-T1):
  - E0 is done.
  - The real pack and recording pass `factory check`. Decision 0022 holds the hashes for checking that the local recording is unchanged.
  - A local `factory.yaml` now exists. Commands that load config need `--env-file .env`.

---

## 2026-11-14 · E0-S7-T2 · Plan checks and `factory check` on the Jira plan · Done

- Commit: 387c154
- Files changed:
  - New: src/factory/checks/plan_checks.py, tests/unit/test_plan_checks.py, tests/fixtures/jira/{ready-recording,broken-recording}/, docs/decisions/0021-plan-checks-interpretations.md.
  - Changed: src/factory/cli.py (`--jira`), src/factory/checks/__init__.py (exports), tests/integration/test_cli_check.py, tests/fixtures/ready-pack/build-input/00-manifest.md (adds a "Target codebase root" section), tools/jira_mock/README.md (retired), CLAUDE.md, docs/build-plan.md (subtasks ticked).
- API:
  - `check_plan(plan, index, roots, allowed_root_files) -> PlanCheckResult(problems, findings)`, where `.ready` means no problems.
  - `check_jira_plan(pack_path, jira_config, plan_checks_config)` parses the pack, loads the recording, and runs `check_plan`. Loader and index errors become problems.
  - `codebase_roots(docs)` gives the folder entries (ending in `/`) in the fenced blocks of `00-manifest.md` sections whose heading contains "codebase root".
  - `DriftFinding(stop_code, subject, message)`, where `str()` gives `STUCK-MISSING-INFO <task|AC>: <message>`.
- Interpretations (decision 0021, flag if wrong):
  - Roots come only from the manifest. Root files need `allowed_root_files`. The test folder is `tests/`.
  - Globs match one path part at a time, so `*` does not cross `/`.
  - Each task has 1 to 8 files, with no duplicates and only safe relative paths. A task depends only on tasks.
  - An AC in no story is drift, not a readiness failure.
  - The interim checker's cross-story file-conflict rule is not implemented.
- Checks:
  - `uv run pytest tests/unit/test_plan_checks.py` → 45 passed. `uv run pytest` → 242 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check src/ tests/`, `ruff format --check src/ tests/` and `mypy src/` (strict) are clean.
  - `uv run factory check tests/fixtures/ready-pack --config <template with project_key PROJ> --jira tests/fixtures/jira/broken-recording` → `NOT READY`, exit 1. It names these problems:
    - PROJ-3 has 9 files, and `lib/extra.py` is outside the roots.
    - PROJ-6 has no risk.
    - AC-001 is in 2 stories.
    - PROJ-5 has no plain tag for @AC-001 (a result of the same fault).
    - The dependency cycle PROJ-3 -> PROJ-4 -> PROJ-3.
  - With `--jira tests/fixtures/jira/ready-recording` it prints `READY`, exit 0.
  - Done-when cases, each unit-tested:
    - AC in two stories, cycle, more than 8 files, file outside the roots, and missing risk all fail.
    - An unknown AC or BR on a task, and a pack AC with no task, are `STUCK-MISSING-INFO` findings, not problems.
  - Real pack: `codebase_roots` gives `('src/', 'tests/')`.
- Issues found: none
- Open questions: none (interpretations in decision 0021)
- Notes for the next task (E0-S7-T3):
  - Run `uv run --env-file .env factory check <pack> --jira <recording-dir>`. It must print only `READY`. Any `Drift findings` block means the recording is not done.
  - The search query uses `jira.project_key`. Set it in the local `factory.yaml` to the recording's key.
  - Roots for the real pack are `src/` and `tests/`, from the manifest. Files under `tests/` always fail. `Cargo.toml`, `Cargo.lock`, `README.md`, `.gitignore` and `.github/workflows/*.yml` need `plan_checks.allowed_root_files`, as the manifest lists them.
  - Every pack BR must be cited by some task. A task's BR IDs must include every BR its ACs cite in `03-acceptance-criteria.md`.
  - Every story AC needs a plain `@AC-xxx` tag on one of that story's tasks.
  - `tools/jira_mock/` is retired. Don't use it.

---

## 2026-11-14 · E0-S7-T1 · Jira Cloud v3 models, replay transport, and plan loader · Done

- Commit: 78f7a55
- Files changed: src/factory/jira/{api_models,transport,plan_loader}.py (new), src/factory/jira/__init__.py (exports), tests/unit/test_jira_plan_loader.py (new), tests/fixtures/jira/valid-recording/ (new, synthetic project PROJ: 1 epic, 2 stories, 3 sub-tasks, 1 Blocks link, 2 search pages), docs/decisions/0020-jira-loader-shapes-and-rules.md (new), docs/build-plan.md (subtasks ticked)
- Shapes re-confirmed (decision 0020): Atlassian's v3 OpenAPI spec downloaded today is the same version decision 0010 checked (`…73c38b88…`), and the ADF schema is `@atlaskit/adf-schema@57.7.42`. One difference from decision 0010: the spec marks `inwardIssue` and `outwardIssue` both required, but the loader requires exactly one. `nextPageToken` on the last page may be absent or null.
- API:
  - `load_plan(transport, jira_config) -> JiraPlan` and `load_plan_from_recording(jira_config)`, which uses `ReplayTransport(jira.recording_dir)`.
  - `JiraPlan(epics, stories, tasks)` has `stories_of()` and `tasks_of()`.
  - `Task` fields: key, id, summary, story_key, layer, risk, files, ac_ids, br_ids, test_ids (`TestId(ac_id, slice)`, with `str()` giving `@AC-001:api`), depends_on (blocker keys), and checklist (`ChecklistItem(text)`).
  - `JiraPlanError.problems` lists every problem. `JiraTransportError` is raised by the transport; the loader turns it into `JiraPlanError`. `search_query(key, field_ids, token)` builds the exact search query.
- Rules (decision 0020):
  - The loader rejects broken structure. The §7.4 content rules are left to E0-S7-T2: layer and risk present, risk values, file count and roots, test IDs naming the task's ACs, BR coverage, AC ownership, and cycles.
  - A `null` layer or risk loads as `None`. A `null` labels field loads as `()`.
  - A task with no AC IDs (field missing, `null`, or `[]`) is a loader error.
- Interpretations (flag if wrong):
  - The search requests `fields=summary,issuetype,parent,description,issuelinks,status,priority,` followed by the six custom field IDs in `jira.custom_fields` order. E0-S7-T3 must record exactly these queries.
  - A missing or empty Checklist is an error, as in the interim checker.
  - A checklist item that holds anything but paragraphs of text or hard breaks is an error, so no content is dropped without a report.
  - The loader does not check that a `Blocks` dependency is a task.
- Checks:
  - `uv run pytest tests/unit/test_jira_plan_loader.py` → 60 passed. `uv run pytest` → 193 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check src/ tests/`, `ruff format --check src/ tests/` and `mypy src/` (strict) are clean.
  - Done-when cases, each tested:
    - The valid recording loads across 2 search pages.
    - An unmatched method, path, or query fails with "No recorded exchange".
    - Each of these raises `JiraPlanError` naming it: a task missing its AC IDs field, a sub-task whose parent is an Epic, hierarchyLevel 2 or −2, a custom field name missing from `/field`, a `Blocks` link stored on one issue only, and a dangling link.
    - One test combines 6 faults and checks all 6 problems are listed.
- Issues found: none
- Open questions: none
- Notes for the next task (E0-S7-T2):
  - Run the plan checks on the `JiraPlan` from `load_plan_from_recording(config.jira)`, and use `SpecIndex.all_ids()` and the AC entries' `linked_ids` for BR coverage (decision 0011).
  - `factory check` should report `JiraPlanError.problems` as readiness problems.
  - The fixture `tests/fixtures/jira/valid-recording` cites AC-001..003 and BR-01..02, which are not the ready-pack's IDs. For check tests, generate or copy a recording that matches `tests/fixtures/ready-pack`, or adjust the fixture's labels in `tmp_path`.
  - `tools/jira_mock/check_recording.py` is still the interim checker. Retire it (or point its README at `factory check`) once T2 lands.

---

## 2026-11-14 · E0-S6-T3 · Integration: build spec index from input pack · Done

- Commit: 402cb2c
- Files changed: tests/integration/test_spec_index_pack.py (new), docs/build-plan.md (subtasks ticked), docs/build-progress.md
- What the test does:
  - Config: `FACTORY_CONFIG` if set, else `./factory.yaml`. If neither exists (no local `factory.yaml` exists now; it is git-ignored), it copies `factory.yaml.example` to `tmp_path` with `pack_path` set to `examples/tldr-py-to-rust/tldr-py-to-rust`. The pack comes from `config.pack_path` via `load_config`. Placeholder env values are used unless the real environment sets them.
  - Expected IDs come from a separate regex scan of `build-input/*.md` (bold line start, heading start, first table cell; fenced code skipped), not from the parser, so a parser bug can't hide a missing ID. The index must hold exactly that set, and each `get_by_id` must return an entry containing the ID.
  - Every BR in an AC's `linked_ids` must resolve. The test fails if no AC cites any BR, so it can't pass on an empty check.
  - Holdout: records `builtins.open`, `io.open`, `os.scandir` and `os.listdir` while building. It asserts something under `build-input/` was seen, and nothing under `holdout/`.
- Checks:
  - `uv run pytest tests/integration/test_spec_index_pack.py` → 3 passed. `uv run pytest` → 133 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check src/ tests/`, `ruff format --check` and `mypy src/` (strict) are clean.
  - Real pack: the separate scan finds 80 IDs (31 BRs, 49 ACs), the same as the index. No ID errors.
- Issues found: none
- Open questions: none
- Notes for the next task (E0-S7-T1):
  - The Jira plan work is unrelated to the spec index. E0-S7-T2 will use `SpecIndex.all_ids()` and the AC entries' `linked_ids` for the BR-coverage checks (decision 0011).

---

## 2026-11-14 · E0-S6-T2 · Spec index builder · Done

- Commit: 89d728f
- Files changed: src/factory/spec/index.py (new), src/factory/spec/__init__.py (exports), tests/unit/test_spec_index.py (new), docs/build-plan.md (subtasks ticked), docs/build-progress.md
- API: `SpecIndex.from_docs(docs)` and `build_spec_index(pack_path)` (calls `parse_pack`). Also `SpecLookupError`, `SpecIndexError`, `SearchHit`.
  - `get_by_id(id) -> ParsedEntry`: the whole entry (exact `.text`, file, heading, `linked_ids`, line), not just the text, because `get_rule`/`get_criteria` (§7.3) need text and links. Unknown ID raises `SpecLookupError` (a `KeyError` subclass, `.key` holds the ID).
  - `get_section(file, heading) -> str`: exact section text. The heading is normalised like the parser does. Unknown section raises `SpecLookupError`.
  - `search(query) -> list[SearchHit(id, file, section_heading, line)]`: no text. Case-insensitive; every word of the query must appear in the entry's text. Searches ID entries and sections, in file then line order. An empty query returns `[]`.
  - `all_ids()`: BRs then ACs, each by number.
- Rules:
  - Build time raises `SpecIndexError` (`.problems` lists all) when an ID is defined more than once, or when any entry or section links to an ID that is not defined.
  - Repeated headings in one file are all indexed. `get_section` raises `SpecLookupError` ("Ambiguous section ... lines X, Y") rather than guessing. The real pack has no repeated headings.
- Interpretations (flag if wrong):
  - The done-when example `get_section("02-business-rules.md", "Balance")` is from the old pack, so the test uses a synthetic `02-business-rules.md` with a `Balance` heading.
  - Links in plain sections count too, so a section mentioning an undefined ID fails the build.
- Checks:
  - `uv run pytest tests/unit/test_spec_index.py` → 12 passed. `uv run pytest` → 130 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check`, `ruff format --check` and `mypy src/` (strict) are clean.
  - Real pack (scratch run): builds with no errors, 80 IDs (31 BRs, 49 ACs); `get_section("02-business-rules.md", "Cache")` returns the section.
- Issues found: none
- Open questions: none
- Notes for the next task (E0-S6-T3):
  - `build_spec_index(config.pack_path)` already raises on any dangling BR cited by an AC, so the test can assert it builds, then check each AC's `linked_ids` against `all_ids()`.
  - For the holdout check, patch `open` (and `Path.read_text`/`Path.open`, which `parse_pack` uses) and assert no path under `holdout/`.

---

## 2026-11-14 · E0-S6-T1 · Pack parser — extract IDs and sections · Done

- Commit: 403ff7e
- Files changed: src/factory/spec/parser.py (new), src/factory/spec/__init__.py (exports), tests/unit/test_parser.py (new), docs/build-plan.md (subtasks ticked), docs/build-progress.md
- API: `parse_pack(pack_path) -> list[ParsedDoc]`, sorted by file. Also `parse_text(file, text)`, `normalize_heading(text)`, and `PackParseError` (raised when `build-input/` is missing, or when it resolves inside `holdout/`).
  - `ParsedDoc(file, entries, sections)` with `.ids()`.
  - `ParsedEntry(id, text, file, section_heading, linked_ids, line)`. `id` is `None` for a section. `file` is relative to `build-input/` with `/` separators.
- Rules:
  - A BR or AC is *defined* where the ID starts a line in bold, starts a heading, or fills a table row's first cell. This is the same rule as `checks/readiness.py`. The pattern is duplicated, not shared.
  - Entry text is the exact source text. For a bold definition it is the paragraph, up to a blank line, heading, `---`, table row or the next definition. For a heading definition it is the whole section. For a table definition it is the row.
  - Every heading gives a section entry. A section runs to the next heading of the same or higher level, so it includes its subsections, and its text starts with the heading line. Headings are normalised (stripped, whitespace collapsed, closing `#`s dropped).
  - `linked_ids` are the other BR or AC IDs in the entry text, deduplicated, in order of first mention. Lines inside fenced code blocks are never headings or definitions.
- Interpretations (flag if wrong):
  - The plan names `02-business-rules.md` and `03-acceptance-criteria.md`. Neither name is hard-coded: any `build-input/` file can define IDs. This matches the pack-agnostic rule from E0-S5-T1.
  - "Reads all `build-input/` files" means every `*.md` file under `build-input/`, recursively. Other file types are skipped.
  - The parser reports duplicates and does not reject them. E0-S6-T2 decides whether to raise at build time.
- Checks:
  - `uv run pytest tests/unit/test_parser.py` → 14 passed. The symlink test skips itself if it can't create a symlink.
  - `uv run pytest` → 118 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check`, `ruff format --check` and `mypy src/` (strict) are clean.
  - Real pack (scratch script with a spy on `open`): 11 docs, 31 BRs and 49 ACs (all unique), 11 files opened, 0 opens under `holdout/`.
- Issues found: the real pack defines `BR-01`…`BR-31`, but its manifest row and the intro line of `02-business-rules.md` say "BR-01 – BR-30". This is wording inside the pack, so it was left as is. The owner may want to fix the pack.
- Open questions: none
- Notes for the next task (E0-S6-T2):
  - Build `SpecIndex` from `parse_pack()`. Key sections by `(doc.file, section_heading)`. Headings may repeat within a file, so decide what to do with duplicates.
  - The done-when example `get_section("02-business-rules.md", "Balance")` comes from the old pack. The real pack's BR headings are things like `Cache` and `Network`.
  - Section text includes its subsections and the heading line itself.

---

## 2026-11-14 · E0-S5-T2 · Wire `factory check` into the CLI · Done

- Commit: 838d1df
- Files changed: src/factory/cli.py (new), pyproject.toml (`[project.scripts] factory = "factory.cli:app"`), tests/integration/test_cli_check.py (new), tests/fixtures/ready-pack/ and tests/fixtures/broken-pack/ (new), CLAUDE.md (command), docs/build-plan.md (subtasks ticked), docs/build-progress.md
- CLI: `factory check [PACK_PATH] [--config FILE]`.
  - `PACK_PATH` defaults to `pack_path`. The config defaults to `get_config()` (`FACTORY_CONFIG` or `./factory.yaml`).
  - `READY` → exit 0. `NOT READY` plus one `- problem` per line on stdout → exit 1. A config error goes to stderr as `Configuration error:` plus the problems → exit 2.
  - `.env` is still not auto-loaded, so run it as `uv run --env-file .env factory check ...`.
- Decisions (owner, at session start):
  - The smoke pack doesn't exist yet (E1-S6-T3), so the fixtures are synthetic. `ready-pack` is a tiny made-up notes app with 3 BRs, 3 ACs and 2 made-up HS rows, and its limits match `factory.yaml.example`. `broken-pack` is a copy with `03-test-plan.md` removed.
  - The owner approved running `factory check` on the real pack. It reads `holdout/hidden-scenarios.md` and keeps only the IDs. Claude did not open the file.
- Checks:
  - `uv run --env-file .env factory check --config factory.yaml.example examples/tldr-py-to-rust/tldr-py-to-rust` → `READY`, exit 0.
  - `uv run --env-file .env factory check --config factory.yaml.example tests/fixtures/broken-pack` → `NOT READY` and `- Missing required document: build-input/03-test-plan.md`, exit 1.
  - `uv run pytest tests/integration/test_cli_check.py` → 7 passed. This includes a subprocess run of the installed `factory` script. `uv run pytest` → 104 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check`, `ruff format --check` (src/ and tests/) and `mypy src/` (strict) are clean.
- Issues found: there is no local `factory.yaml` (it is git-ignored and the owner's file), so the done-when runs used `--config factory.yaml.example`, whose limits match the real pack's policy.
- Open questions: none
- Notes for later tasks:
  - E0-S7-T2 adds `--jira <recording-dir>` to this same `check` command in `cli.py`. Keep exit codes 0, 1 and 2.
  - E1-S6-T3 may replace `tests/fixtures/ready-pack` and `broken-pack` with the smoke pack. `test_cli_check.py` expects only `03-test-plan.md` to be missing from the broken pack.
  - New commands go on `factory.cli.app` with `@app.command()`. `@app.callback()` keeps `factory <cmd>` a command group.

---

## 2026-11-14 · E0-S5-T1 · Port validate_pack.py as a library function · Done

- Commit: 747f3d4 (the commit titled "E0-S5-T1: readiness check as a library function")
- Files changed: src/factory/checks/readiness.py (new), src/factory/checks/__init__.py (exports `check_pack`, `ReadinessError`), tests/unit/test_readiness.py (new), docs/build-plan.md (subtasks ticked), docs/build-progress.md
- API: `check_pack(pack_path, config: FactoryConfig) -> None` raises `ReadinessError(problems: list[str])` listing every problem. `str(error)` starts with `Pack is NOT READY:` and lists one problem per line.
- Checks:
  - `uv run pytest tests/unit/test_readiness.py` → 20 passed. `uv run pytest` → 97 passed, 1 skipped (PostgreSQL opt-in).
  - `ruff check`, `ruff format --check` and `mypy src/` (strict) are clean.
  - Smoke test (scratchpad script, not committed): a copy of the real pack's `build-input/` plus a made-up two-row holdout file → `READY`. The same copy with `08-test-plan.md` removed → `NOT READY` listing `Missing required document: build-input/08-test-plan.md`.
- How it stays pack-agnostic:
  - Required documents are the backticked first-column rows under the manifest heading that mentions "documents".
  - A BR or AC is *defined* where the ID starts a line in bold, starts a heading, or fills a table row's first cell. Other mentions are citations, so the test plan's `| ... | AC-001 |` rows are not duplicates.
  - BR citations are checked in every document that defines ACs.
  - The autonomy policy is the manifest document whose purpose mentions "autonomy". Its limits table sits under a heading that mentions "limit".
  - Gap messages keep the pack's ID width (`BR-02`, `AC-002`).
- Limits: each policy row is mapped to `factory.yaml` (`limits.*`, `escalation.reminder_hours`, `models.tiers.<tier>.max_turns`, and `budget_stop_pct` = `budget_stop_ratio` × 100). The first number in the value cell is compared. A mismatch, or a policy limit with no matching `factory.yaml` setting, is reported as `STUCK-CONFLICT: ...`. Limits the policy leaves out are not checked.
- Interpretations (flag if wrong):
  - Plan wording "never open `holdout/`" vs. the HS ID check: `hidden-scenarios.md` is opened line by line and only the first-cell `HS-nn` ID is kept. Scenario text is never stored, returned or reported, and tests assert it never shows up in a problem.
  - The plan names `15-autonomy-policy.md`, but the real pack uses `10-autonomy-policy.md`. Neither name is hard-coded: the manifest decides.
  - Problems that `validate_pack.py` doesn't report: no BR or AC definitions at all, no autonomy policy declared, no limits table, and a manifest entry that points outside `build-input/`.
- Issues found: the "done when" line refers to "the broken pack from E0-S5-T2". That fixture doesn't exist yet, so the unit tests build their own broken packs in `tmp_path` (agreed with the owner at session start).
- Open questions: none
- Notes for the next task (E0-S5-T2):
  - `cli.py` should call `factory.checks.check_pack(path, config)`, print `READY`, or print `NOT READY` followed by `error.problems`.
  - The check needs a `FactoryConfig`, so `factory check` loads config (`get_config()` or `--config`). Config loading requires `LLM_PROXY_URL`, `LLM_PROXY_ADMIN_KEY` and `DATABASE_URL` to be set.
  - The auto-mode classifier blocks Claude from reading the real `holdout/` folder, even with grep. Running `factory check` on the real pack reads `hidden-scenarios.md` (IDs only), which may need the owner's approval.

---

## 2026-11-14 · LLM proxy serves every tier with Haiku for now · Plan change

- Commit: the commit titled "Plan change: route all tiers to Haiku (decision 0019)"
- Files changed: containers/llm-proxy/config.yaml (owner's edit plus a comment), tests/unit/test_llm_proxy_config.py (each backend must be a tier model, not an exact match), docs/decisions/0019-route-all-tiers-to-haiku.md (new), docs/build-progress.md
- Decision: the owner routed `claude-opus-5-5`, `claude-sonnet-5-5` and `claude-haiku-5-5` all to `anthropic/claude-haiku-5-5` and wants it kept that way for now (decision 0019). `models.tiers` is unchanged.
- Checks: `docker compose restart llm-proxy` → healthy. `GET /model/info` shows all three names → `anthropic/claude-haiku-5-5`. `uv run pytest` → 77 passed, 1 skipped. `ruff` is clean.
- Notes for later tasks:
  - Strong and moderate roles run on Haiku for now, so judge early output quality with that in mind.
  - Cost reconciliation (§7.17, E1): check which model name the SDK prices by. Proxy spend is at Haiku prices.
  - Separate servers for deployment: the owner raised it on 2026-11-14 and it's on hold, with nothing decided or changed. It conflicts with decision 0008 (local-first). Ask the owner before planning it.

---

## 2026-11-14 · E0-S4-T1 · docker-compose.yml with Langfuse and the LLM proxy · Done

- Commit: 040afb6
- Files changed: docker-compose.yml, containers/llm-proxy/config.yaml, containers/{builder,verifier,factory}/Dockerfile (stubs), tests/unit/test_llm_proxy_config.py, .env.example, CLAUDE.md (commands, layout), docs/build-plan.md (subtasks ticked), docs/decisions/0016-langfuse-v4-self-hosting.md, 0017-litellm-proxy-api.md, 0018-postgres-no-firewall-rule.md (new), 0015 (pointer)
- Decisions (owner, 2026-11-14):
  - LiteLLM virtual keys need a PostgreSQL database. The owner chose role and database `litellm` / `litellm` on the Windows service and created them (decision 0017).
  - The firewall rule for 5432 and any `listen_addresses` change are dropped to keep things simple. `pg_hba.conf` (loopback-only, `scram-sha-256`) is unchanged and is the guard (decision 0018).
- Found: Docker Desktop containers reach `host.docker.internal:5432` from **`127.0.0.1`** (`inet_client_addr()`), so no Docker subnet entry is needed. Langfuse's current major is v4; it was pinned at 4.70.1 and needs the same stores as v3 (decision 0016).
- Checks (all in `host` mode):
  - `docker compose up -d` → `docker compose ps`: clickhouse, langfuse, langfuse-worker, llm-proxy, minio, redis all `(healthy)`. Published ports are only `127.0.0.1:3000->3000` (langfuse) and `127.0.0.1:4000->4000` (llm-proxy). There is no `factory` container; `--profile container config --services` lists `factory`.
  - Langfuse: `GET /api/public/health` → `{"status":"OK","version":"4.70.1"}`. There are 84 tables in database `langfuse` on the Windows service, plus org/project `software-factory`. `GET /api/public/projects` with the `.env` keys → 200. `/auth/sign-in` → 200.
  - Proxy: `GET /health/readiness` → `{"status":"healthy","db":"connected"}`. Startup log lists exactly claude-opus-5-5, claude-sonnet-5-5 and claude-haiku-5-5.
  - Session-key flow: `/key/generate` (models=[haiku], max_budget 0.5, duration 10m) worked. That key asking for `gpt-4o` or `claude-opus-5-5` → 403. Admin key asking for `gpt-4o` → 400 "Invalid model name". `/key/info` (sha256) → spend 0.0. `/key/delete` by alias → deleted, and the key then gets 401.
  - `builder-net` container: `llm-proxy:4000` reachable. `host.docker.internal` does not resolve, and `192.168.65.254`, `172.17.0.1` and `172.18.0.1` on port 5432 are refused. No internet (`api.anthropic.com` bad address), and `langfuse:3000` unreachable.
  - Host: `psql $DATABASE_URL -c "SELECT 1"` → `1`.
  - `ANTHROPIC_API_KEY` is in the env of `llm-proxy` only (checked with `docker inspect` on every container).
  - `ruff check`, `ruff format --check`, `mypy src/` → clean; `uv run pytest` → 77 passed, 1 skipped (opt-in integration test).
- Notes for later tasks:
  - `.env` now has generated values for the Langfuse secrets, `LANGFUSE_PUBLIC_KEY`/`SECRET_KEY`, `LLM_PROXY_ADMIN_KEY`, `LITELLM_SALT_KEY` and the Langfuse owner login (`LANGFUSE_INIT_USER_EMAIL` / `_PASSWORD`). `ANTHROPIC_API_KEY` is still empty, so real model calls need the owner to set it, then run `docker compose up -d llm-proxy`.
  - E1 session keys: use the API in decision 0017. Pass the key's sha256 to `/key/info`, and revoke with `/key/delete`. Re-check field shapes against the image's `/openapi.json`.
  - `builder-net` is `internal: true`, so it has no package-registry egress yet. The task that builds builder containers must add a registry path (for example an egress proxy) without opening the host. Raise it as an open question if there is no clean way.
  - The Langfuse health probe must use `$HOSTNAME`, not `127.0.0.1`. MinIO publishes no port, so browser media upload is off (decision 0016).
  - In Git Bash, run `docker run` commands that take container paths with `MSYS_NO_PATHCONV=1`.

---

## 2026-11-13 · PostgreSQL stays a Windows service, out of Docker Compose · Plan change

- Commit: the commit titled "Plan change: PostgreSQL as Windows service (decision 0015)"
- Files changed: docs/decisions/0015-postgres-windows-service.md (new), docs/decisions/0008-local-first-deployment.md (pointer), docs/build-plan.md (E0-S4-T1 rewritten, E5 README subtask), docs/factory-brief.md (§4, §6 addresses, §12 E0 row), .env.example, README.md, docs/build-progress.md
- Decision: in answer to the E0-S3-T2 note on the port 5432 clash, the owner chose to use only the Windows service `postgresql-x64-17`, with no PostgreSQL in Docker Compose. Asked where Langfuse's database goes, the owner chose the same Windows service, with its own `langfuse` role and database (decision 0015).
- Checks: n/a. Plan-only change, no code written.
- Notes for the next task (E0-S4-T1):
  - First subtask needs the owner: create role/database `langfuse` on the Windows service, then set up `pg_hba.conf` and the Windows Firewall rule for 5432 (decision 0015). Ask before editing any system config yourself.
  - **Already done by the owner (verified 2026-11-13):** role `langfuse` / password `langfuse` and database `langfuse` (owner `langfuse`) exist; `psql -U langfuse -d langfuse` connects. Still to do: `pg_hba.conf` and the firewall rule.
  - Pin the Langfuse version first; v3 also needs ClickHouse, Redis, and a blob store. These stay in Compose with no published ports.
  - Containers reach PostgreSQL at `host.docker.internal:5432`. Find the source address Docker Desktop containers actually use, so `pg_hba.conf` can name that subnet.
  - Test whether a `builder-net` container can open `host.docker.internal:5432`. If it can and there is no clean block, raise it as an open question rather than guessing.

---

## 2026-11-13 · E0-S3-T2 · Alembic setup and initial migration · Done

- Commit: 64c38c4
- Files changed: src/factory/db/models.py, src/factory/db/session.py, src/factory/db/alembic.ini, src/factory/db/env.py, src/factory/db/script.py.mako, src/factory/db/migrations/versions/0001_init.py, tests/unit/test_db_models.py, tests/unit/test_db_session.py, tests/integration/test_migrations.py, CLAUDE.md (commands), docs/build-plan.md (subtasks ticked)
- Checks:
  - `uv run alembic -c src/factory/db/alembic.ini upgrade head` against local PostgreSQL 17.6 → `Running upgrade  -> 0001`; 10 factory tables in `public`
  - `uv run alembic -c src/factory/db/alembic.ini downgrade -1` → `Running downgrade 0001 -> `; 0 factory tables left (only the empty `alembic_version`)
  - `uv run alembic -c src/factory/db/alembic.ini check` after upgrade → `No new upgrade operations detected.`
  - `pg_dump --schema-only` of the migrated schema vs. `metadata.create_all()`: identical (252 lines each), 12 `ON DELETE RESTRICT` FKs
  - `FACTORY_TEST_DATABASE_URL=... uv run pytest tests/integration` → `1 passed`
  - `uv run pytest` → `75 passed, 1 skipped` (the skip is the opt-in PostgreSQL test)
  - `uv run mypy src/` (strict) → `Success: no issues found in 17 source files`
  - `uv run ruff check src/ tests/` → `All checks passed!`; `uv run ruff format --check src/ tests/` → `21 files already formatted`
- Decisions: none new. Decision 0014 applied: `_audit_fk()` in `models.py` gives `ON DELETE RESTRICT` on the 12 FKs from `events`/`costs`/`escalations`/`session_records` to `runs`/`stories`/`tasks`; all others stay `CASCADE` (`costs.session_record_id`, `decisions.*` included). Choices made inside the task:
  - **Index naming convention** changed before the freeze from `ix_%(column_0_N_label)s` to `ix_%(table_name)s_%(column_0_N_name)s`. Single-column names are unchanged (`ix_tasks_story_id`); composite names shrink, e.g. `ix_attempts_task_id_attempts_check_name_attempts_fingerprint` (60 chars, near PostgreSQL's 63 limit) → `ix_attempts_task_id_check_name_fingerprint`.
  - **`DATABASE_URL` fallback:** `factory.db.session.database_url()` reads the environment first, else only the `DATABASE_URL` line of `./.env`, so the done-when command works without exporting it. No dotenv dependency; nothing else is loaded into the environment.
  - **Alembic layout:** `script_location` is `src/factory/db` itself (holds `env.py`, `script.py.mako`); `version_locations = migrations/versions`. Revision IDs are explicit (`--rev-id 0001`).
  - **PostgreSQL migration test is opt-in** via `FACTORY_TEST_DATABASE_URL` and refuses to run if factory tables already exist, so `uv run pytest` never drops tables in a real database.
- Issues found: none in the code. A first schema comparison used a malformed grep that compared two empty files and printed "identical"; it was redone correctly with a Python filter (result above).
- Open questions: none
- Notes for the next task:
  - E0-S4-T1 (Docker Compose) adds a `postgres:17` container on port 5432, and the owner's Windows service `postgresql-x64-17` already listens on 5432. The two will clash. Either publish the container on another host port (e.g. `127.0.0.1:5433`) and say so in `.env.example`, or have the owner stop the Windows service. Ask the owner which one.
  - The owner's local `factory` database is left migrated down (no factory tables, empty `alembic_version`). Run `upgrade head` before any task that needs the tables.
  - Later tasks get sessions through `factory.db.session.get_session_factory()`. `get_engine()` is cached per URL. Unit tests keep using in-memory SQLite (see `tests/unit/test_db_models.py`).
  - New migrations: see the CLAUDE.md "Commands" section.

---

## 2026-11-13 · Schema choices confirmed before E0-S3-T2 · Plan change

- Commit: the commit titled "Plan change: confirm schema choices (decision 0014)"
- Files changed: docs/decisions/0014-db-schema-choices.md, docs/build-plan.md (E0-S3-T2 subtask added), docs/build-progress.md
- Decision: the owner confirmed the E0-S3-T1 schema choices (VARCHAR + CHECK enums, JSON lists on `tasks`, one `escalations` table with `kind`) with one change: FKs from the audit tables `events`, `costs`, `escalations`, `session_records` to `runs`/`stories`/`tasks` become `ON DELETE RESTRICT`; all other FKs stay `CASCADE` (decision 0014).
- Checks: n/a. Plan-only change, no code written.
- Notes for the next task (E0-S3-T2):
  - **Do the RESTRICT change in `models.py` first** (new first subtask), with a unit test, then generate `0001_init.py` so the first migration carries it. The existing E0-S3-T1 test that may assume cascade on these tables must be updated.
  - Also read the E0-S3-T1 entry below for its notes for this task.
  - **Local PostgreSQL is ready**: the owner's Windows service `postgresql-x64-17` (PostgreSQL 17) runs on port 5432; role `factory` / password `factory` and database `factory` (owner `factory`) were created on 2026-11-13. `psql` is at `C:\Program Files\PostgreSQL\17\bin\psql.exe`. Docker (E0-S4-T1) is not needed for this task.
  - `.env` is created by the owner from `.env.example`; only `DATABASE_URL=postgresql+psycopg://factory:factory@localhost:5432/factory` is needed here. Alembic `env.py` reads `DATABASE_URL` directly, not via `load_config` (which also requires `LLM_PROXY_URL` and `LLM_PROXY_ADMIN_KEY`). If `.env` is missing at session start, ask the owner.
  - The server listens on `0.0.0.0`; the owner was advised to limit it to localhost or firewall port 5432 (decision 0008 spirit). Not a blocker.

---

## 2026-11-13 · E0-S3-T1 · SQLAlchemy models for all factory tables · Done

- Commit: 57b73ce
- Files changed: src/factory/db/models.py, src/factory/db/__init__.py, tests/unit/test_db_models.py, docs/build-plan.md (subtasks ticked)
- Checks:
  - `uv run python -c "from factory.db.models import Run, Story, Task; print('ok')"` → `ok`
  - `uv run mypy src/` (strict) → `Success: no issues found in 14 source files`
  - `uv run pytest tests/unit/test_db_models.py` → `12 passed in 0.91s`; full suite `55 passed in 1.65s`
  - `uv run ruff check src/ tests/` → `All checks passed!`; `uv run ruff format --check src/ tests/` → `16 files already formatted`
- Decisions: none new. Schema choices made inside the task, since §7.2 names only the tables (owner may want to confirm before E0-S3-T2 freezes them in `0001_init`):
  - Enums are `VARCHAR` + named `CHECK` constraints (`native_enum=False`), storing values (`"high"`, `"STUCK-CONFLICT"`), so adding a value later only changes a constraint.
  - `tasks` stores `files`, `test_ids`, `linked_ids`, `depends_on` (Jira keys), `subtasks` as JSON lists; `layer`, `commit_sha`.
  - `escalations` tracks all three GitHub-issue flows via `kind` (`escalation`, `plan_approval`, `release`); `stop_code` is required only for `kind='escalation'`. Holds `ids`, `question`, `options`, `issue_ref` (URL or dry-run path), `answer`, `status` (`open`/`resolved`).
  - `plan_reviews`: unique (`task_id`, `round`, `reviewer`); `stop_code` only on `block`; a critic `block` must name MISSING-INFO, CONFLICT, POLICY, or SAFETY (§7.10); adds a `reason` column.
  - `costs` has `role`, `tier`, `model`, tokens, `cost_usd` `Numeric(12,6)`, `cost_method` (`sdk`/`computed`), `proxy_cost_usd` for proxy reconciliation (§7.17).
  - `session_records`: `session` path is unique; `task_id` nullable for story-level roles; `verified`/`agent_notes` JSON; `trimmed` flag.
  - All FKs are `ON DELETE CASCADE`; `events`, `costs`, `escalations`, `session_records` carry `run_id` plus nullable `story_id`/`task_id`.
- Issues found: none
- Open questions: none
- Notes for the next task:
  - Use `factory.db.metadata` (= `Base.metadata`) as Alembic `target_metadata`. Naming convention is in `NAMING_CONVENTION` (e.g. `pk_tasks`, `uq_tasks_story_id_jira_key`, `ck_tasks_task_risk`, `fk_tasks_story_id_stories`); autogenerate will produce these names.
  - JSON columns use `JSON().with_variant(JSONB(), "postgresql")` → JSONB on PostgreSQL.
  - Timestamps use `server_default=func.now()`; `updated_at` also has Python-side `onupdate`.
  - `StopCode`, `Role`, `Risk`, `Verdict` etc. live in `factory.db.models`. E2-S1-T2 should import `StopCode` from here rather than defining a second enum. A test asserts `Role` values equal `config.ROLES`.
  - Unit tests run on in-memory SQLite with `PRAGMA foreign_keys=ON`; real PostgreSQL is first needed in E0-S3-T2.

---

## 2026-11-13 · E0-S2-T1 · Load factory.yaml and environment variables · Done

- Commit: 5acbe56
- Files changed: src/factory/config.py, tests/unit/test_config.py, docs/build-plan.md (subtasks ticked)
- Checks:
  - `uv run pytest tests/unit/test_config.py` → `43 passed in 0.70s`
  - `uv run ruff check src/ tests/` → `All checks passed!`; `uv run ruff format --check src/ tests/` → `14 files already formatted`
  - `uv run mypy src/` (strict) → `Success: no issues found in 13 source files`
- Done-when coverage: missing `LLM_PROXY_URL` / `LLM_PROXY_ADMIN_KEY` → `ConfigError` (test_missing_required_env_var); `ANTHROPIC_API_KEY` is never read (test_anthropic_api_key_never_required_or_read); §6 template loads with `reminder_hours: 0.5`, `task_budget_usd: 2.00`, `max_turns` 20/40/60 (test_template_loads_with_decision_0013_values); workspace_root resolution (test_workspace_root_*); `model_for("critic")` is strong; unknown tier → `ConfigError` (test_role_mapped_to_unknown_tier).
- Decisions: none new. Choices made inside the task (owner may want to confirm):
  - Required env vars: `LLM_PROXY_URL`, `LLM_PROXY_ADMIN_KEY`, `DATABASE_URL` always; `GITHUB_TOKEN` only when `github.dry_run: false`. Langfuse, Sentry, and `NOTIFY_WEBHOOK_URL` are optional (read when set).
  - Relative `pack_path` and `jira.recording_dir` are resolved against the config file's folder, the same as `workspace_root`.
  - Unknown keys in `factory.yaml` are rejected (catches typos). `models.roles` must name exactly the 11 §7.6 roles.
- Issues found: none
- Open questions: none
- Notes for the next task:
  - API: `load_config(path, environ=None)` and `get_config()` (cached by `functools.cache`; tests call `get_config.cache_clear()`). Path from `FACTORY_CONFIG`, default `factory.yaml` in the current folder.
  - `ConfigError.problems` is the list of every problem; env and file problems are reported together.
  - Env values live on `config.env` (`EnvConfig`); secrets are `SecretStr`, so `config.env.database_url.get_secret_value()` gives the URL.
  - `.env` is NOT auto-loaded (no python-dotenv dependency). Use `uv run --env-file .env ...` or export the variables.
  - Path helpers (`runs_dir`, `worktrees_dir`, `bundles_dir`, `rpi_dir`, `jira_dir`, `holdout_dir`, `verifier_dir`) reject IDs containing `/`, `\`, `..`, or empty, with `ValueError`.
  - `model_for(role, replan=False)` returns a `ModelTier` (model, effort, max_turns, price_per_mtok.input/output); unknown role → `ConfigError`.
  - Tests use `factory.yaml.example` directly as the valid fixture; keep it in sync with §6.

---

## 2026-11-13 · E0-S1-T1 · Initialize uv project and source layout · Done

- Commit: ad99a0d
- Files changed: pyproject.toml, uv.lock, src/factory/__init__.py, src/factory/py.typed, src/factory/{graph,agents,jira,rpi,spec,checks,escalation,records,db,observability,release}/__init__.py, .gitignore, .env.example, factory.yaml.example, README.md
- Checks:
  - `uv run python -c "import factory; print('ok')"` → `ok`
  - `uv run ruff check src/` → `All checks passed!`
  - `uv run mypy src/` (strict) → `Success: no issues found in 12 source files`
  - `uv lock` → `Resolved 395 packages`
- Pinned versions: openhands-sdk, openhands-tools, openhands-workspace **1.62.0** (latest 1.x on 2026-11-13); langgraph 1.2.21; langgraph-checkpoint-postgres 3.2.0; mcp 2.3.0; pydantic 2.14.3; pyyaml 6.0.3; sqlalchemy 2.1.8; psycopg[binary] 3.3.9; alembic 1.20.1; pygithub 2.10.0; typer 0.29.1; opentelemetry-sdk and opentelemetry-exporter-otlp-proto-http 1.45.2; sentry-sdk 2.75.0. Dev: ruff 0.17.5, mypy 2.4.1, pytest 9.2.0, types-pyyaml.
- Decisions: none new.
- Issues found: brief §5 layout comment on `tools/jira_mock/` still cites decision 0009, which was deleted in the last plan change. Left untouched (out of this task's scope).
- Open questions: none
- Notes for the next task:
  - uv uses its own CPython 3.12.12, not the system Python 3.12.7. `requires-python` is `>=3.12,<3.13`.
  - Build backend is `uv_build`; the package lives at `src/factory/`. No `factory` console script yet — add `[project.scripts] factory = "factory.cli:app"` when `cli.py` exists.
  - `pyyaml` (plus `types-pyyaml`) was added for config loading. `.env` and `factory.yaml` are git-ignored; only the `.example` files are committed.
  - `factory.yaml.example` is the §6 template verbatim, with a two-line header comment. It parses with `yaml.safe_load`.
  - The OpenHands SDK prints a banner on import; set `OPENHANDS_SUPPRESS_BANNER=1` to hide it.

---

## 2026-11-13 · Remove all LeaveFlow references from factory design · Plan change

- Commit: bcf2c01
- Files changed: docs/factory-brief.md, docs/build-plan.md, docs/build-progress.md, docs/decisions/0006, 0010, 0011, 0013 (modified), docs/decisions/0009 (deleted), CLAUDE.md, tools/jira_mock/ (README, check_recording.py, plan_rules.py modified; leaveflow_plan.py, generate_recording.py deleted)
- Decision: no new decision record — this is a cleanup, not a design choice.
- Changes:
  - `factory-brief.md`: every LeaveFlow-specific path, count, and name replaced with generic placeholders. Config template uses `<pack-name>` and `<KEY>`. JSON example uses `PROJ-*` keys.
  - `build-plan.md`: coverage table, E0-S5-T2, E0-S6-T1/T3, E0-S7-T3, E1-S6-T3, E4-S4-T1, E5-S1-T1/T2, and open questions Q3/Q10/Q11/Q12 all generalised. E0-S6-T3 test file renamed `test_spec_index_pack.py`.
  - Decision records: 0006 and 0010 genericised; 0009 deleted; 0011 and 0013 stripped of LeaveFlow specifics.
  - `tools/jira_mock/`: `leaveflow_plan.py` and `generate_recording.py` deleted. `ALLOWED_ROOT` in `plan_rules.py` emptied (each pack sets its own). `check_recording.py` derives project key/name from the recording itself. `README.md` rewritten.
- Checks: `grep -ri leaveflow docs/factory-brief.md docs/build-plan.md docs/decisions/ tools/ CLAUDE.md` → no matches.
- Notes for the next task (E0-S1-T1): unchanged.

---

## 2026-11-13 · Relax pack format for migration projects · Plan change

- Commit: (this entry)
- Files changed: docs/factory-brief.md, docs/build-progress.md
- Decision: no new decision record — this is a scope relaxation, not a new option that requires a choice.
- Changes:
  - §2 `build-input/`: replaced the hardcoded "17 documents, `00-manifest.md` to `16-backend-design.md`" with a content-based description. Required content types are now: BRs, ACs, test plan, release plan, and autonomy policy. The manifest declares the project type (`new_development`, `migration`, or other). Migration packs additionally declare a source codebase, equivalence criteria, and source-stack docs. LeaveFlow specifics (17 docs, 41 BRs, 49 ACs, 33 HS) are noted as examples, not requirements.
  - §2 Rules: generalized `15-autonomy-policy.md` to "the autonomy policy document (declared in the manifest)".
  - §6 config template: added optional `source_repo` comment for migration packs.
  - §7.4 plan check: generalized "every file fits the app's code structure" to "every file is within a codebase root declared in the pack". Migration packs may declare both a source and a target codebase root; files in either are permitted.
  - §11 smoke pack: removed "a small API" and "new development" assumption; the project type may be chosen for coverage.
- Checks: n/a — plan-only change, no code written.
- Notes for the next task (E0-S1-T1): unchanged. These edits do not affect any E0-S1-T1 subtasks.

---

## 2026-11-12 · Task budget raised to $2 · Plan change

- Commit: the commit titled "Plan change: raise task_budget_usd to 2.00 (decision 0013)"
- Files changed: docs/decisions/0013-run-clock-reminders-task-budget.md, docs/decisions/0004-model-tiers.md, docs/factory-brief.md (§6), docs/build-plan.md (E0-S2-T1, E2-S2-T1, Q6), docs/build-progress.md
- Decision: the owner raised `task_budget_usd` from $1.00 to $2.00 (decision 0013 amended). Turn limits are unchanged (20/40/60). If all 48 LeaveFlow tasks spent the full $2, that is $96, plus about $20 of story overhead, under the $135 point where new work stops.
- Checks: n/a. Plan-only change, no code written.
- Notes for the next task (E0-S1-T1): **read the entry "Handoff check before E0-S1-T1" further down for this task's notes** (ignore its Q4 line, which is answered). Copy `factory.yaml.example` from the §6 template as it now stands, with `task_budget_usd: 2.00`. In step 2 of §13.3, `HEAD` should be this entry's commit.

---

## 2026-11-12 · Q1, Q2, Q6 answered: run clock, reminders, task budget, turn limits · Plan change

- Commit: the commit titled "Plan change: answer Q1, Q2, Q6 (decision 0013)"
- Files changed: docs/decisions/0013-run-clock-reminders-task-budget.md (new), docs/decisions/0004-model-tiers.md (values now set), docs/factory-brief.md (§6 template and paragraph), docs/build-plan.md (E0-S2-T1, E2-S2-T1, E2-S4-T3, open questions), docs/build-progress.md
- Decision: docs/decisions/0013-run-clock-reminders-task-budget.md. The owner chose:
  - Q1: time spent waiting for the owner counts toward neither `run_hours` nor `story_minutes`.
  - Q2: `reminder_hours: 0.5`, a reminder every 30 minutes.
  - Q6: `task_budget_usd: 1.00`, with `max_turns` strong 20, moderate 40, cheap 60 (Claude's recommendation, accepted).
- Risk: the unmeasured worst case per task was $2–3, so with $1 a task that needs retries may stop with `STUCK-LIMIT`. E2-S2-T1 checks the values against measured smoke-run costs.
- Found while applying Q1: no plan task enforced `run_hours`. E2-S2-T1 now adds a `RunClock`.
- Checks: n/a. Plan-only change, no code written.
- Open questions still open: Q7 only (live Jira, out of MVP scope).
- Notes for the next task (E0-S1-T1): **read the entry "Handoff check before E0-S1-T1" further down for this task's notes**, and ignore its line about Q4, which is answered. `factory.yaml.example` copies the §6 template as it now stands. `task_budget_usd`, `max_turns`, and `reminder_hours` now have values there, not `null`. In step 2 of §13.3, `HEAD` should be this entry's commit.

---

## 2026-11-12 · Q4 answered: `task_target_minutes` is a guideline · Plan change

- Commit: the commit titled "Plan change: task_target_minutes is a guideline (Q4, decision 0012)"
- Files changed: docs/decisions/0012-task-target-minutes-guideline.md (new), docs/factory-brief.md (§6 comment, §7.10 note), docs/build-plan.md (E2-S2-T1, Q4), docs/build-progress.md
- Decision: docs/decisions/0012-task-target-minutes-guideline.md. A task running past `task_target_minutes` is never stopped. It gets one warning event, because the story limit, the stall watchdog, and `task_budget_usd` already catch a stuck task. The owner chose this.
- Checks: n/a. Plan-only change, no code written.
- Open questions still open: Q1, Q2 (before E2), Q6 (before E2 ends), Q7 (live Jira, out of MVP scope).
- Notes for the next task (E0-S1-T1): **read the entry below, "Handoff check before E0-S1-T1", for this task's notes.** Ignore its last line about Q4, which this entry answers. `factory.yaml.example` copies `task_target_minutes: 45` with the new §6 comment. In step 2 of §13.3, `HEAD` should be this entry's commit.

---

## 2026-11-12 · Handoff check before E0-S1-T1 · Plan change

- Commit: the commit titled "Planning: handoff check before E0-S1-T1". It changes only this log, so it should be `HEAD` at the start of the next session. Before it, `HEAD` was 974e7bb and the working tree was clean.
- Why: the owner asked that the next session can start E0-S1-T1 with everything in order. This entry gathers the E0-S1-T1 notes that were spread over earlier entries, because the session-start hook shows only the latest entry.
- Checks:
  - `git status`: clean. The status table's task counts match the plan headings (E0 13, E1 15, E2 11, E3 13, E4 10, E5 5).
  - `python scripts/session_start.py` prints the status table, the "Next task" line, and the latest entry.
  - `check_recording.py` on `examples/leaveflow-jira/`: `READY`, exit 0 (49/49 ACs, 41/41 BRs).
  - The E0-S1-T1 plan entry agrees with brief §4, §5, §6 and decisions 0008 and 0011.
  - Toolchain on this machine: uv 0.9.7, Docker 29.6.2, git 2.47.1. uv had no Python 3.12 of its own (only LibreOffice's and Anaconda's), so `uv python install 3.12` installed cpython 3.12.12. uv prefers its own installs, so `uv` commands for Python 3.12 use it.
- `cost-breakdown.pdf` is no longer in the repository root. If it reappears, it is the owner's file: leave it untracked and do not treat it as a mismatch.
- Notes for the next task (E0-S1-T1):
  - Step 2 of §13.3: `HEAD` should be this entry's commit. Earlier pairs of "content commit, then progress-log commit" are normal.
  - `.gitignore` already has `examples/` and `__pycache__/`. Extend it and do not replace it; add `runs/` and `.factory-workspace/` (§7.13).
  - Pin `openhands-sdk` at the exact latest 1.x release on PyPI (1.62.0 when noted on 2026-11-12; needs Python ≥ 3.12). Confirm the version and record it here. Do not add `claude-agent-sdk`.
  - Copy `factory.yaml.example` from the §6 template as it stands. It already has `pack_path`, `app_default_branch`, `workspace_root: ./.factory-workspace`, `runtime.orchestrator: host`, `jira`, `limits.task_budget_usd: null`, `models`, `plan_checks.allowed_root_files: []`, `critique`, `llm_proxy`, `escalation`, and `github`.
  - `.env.example`: every env var from §6 with `host`-mode defaults (`LLM_PROXY_URL=http://localhost:4000`, `DATABASE_URL` on `localhost:5432`), a comment giving the `container`-mode values, and a note that `ANTHROPIC_API_KEY` belongs to the LLM proxy only. Never put real values in it.
  - Source tree: empty `__init__.py` packages under `src/factory/` for `graph`, `agents`, `jira`, `rpi`, `spec`, `checks`, `escalation`, `records`, `db`, `observability`, and `release` (§5). `tests/`, `hooks/`, `containers/`, and `docker-compose.yml` belong to later tasks.
  - `tools/jira_mock/` is outside `src/`. Leave it alone; ruff and mypy in "done when" run on `src/` only.
  - Never read the pack's `holdout/`.
- Open question to raise soon: Q4 (`task_target_minutes`: hard limit or guideline) is needed before E0-S2-T1, the task after this one.

---

## 2026-11-12 · Jira mock tools saved · Plan change

- Commit: 5f7704f
- Files changed: tools/jira_mock/ (new: README.md, leaveflow_plan.py, generate_recording.py, check_recording.py, plan_rules.py), CLAUDE.md (Commands), docs/factory-brief.md (§5 layout), docs/decisions/0009 (Regenerating), docs/build-progress.md
- Why: the owner asked to keep the generator and checker, which existed only in a session scratchpad. They are interim tools; E0-S7-T1 and E0-S7-T2 replace the checker with the factory's own loader and `factory check`. Standard library only, so no new dependency.
- Checks: regenerating from `tools/jira_mock/` into a temporary folder gave output byte-identical to `examples/leaveflow-jira/` (`diff -r`: no differences); `check_recording.py` printed `READY` and exited 0.
- Fix: commit 5f7704f also added a Python cache file (`tools/jira_mock/__pycache__/`); dc11bad removes it and adds `__pycache__/` to `.gitignore` (E0-S1-T1 extends `.gitignore` further).
- Note for the next session: `cost-breakdown.pdf` in the repository root is deliberately left untracked and not ignored (owner's instruction). Section 13.3 step 2 should not treat it as a mismatch.

---

## 2026-11-12 · Plan check rules: Q10, Q11, Q12 answered · Plan change

- Commit: 04849ed
- Files changed: docs/decisions/0011-plan-check-rules-q10-q12.md (new), docs/decisions/0009 (new hashes), docs/factory-brief.md, docs/build-plan.md, docs/build-progress.md. Local, git-ignored: `examples/leaveflow-jira/` regenerated.
- Owner accepted all three recommendations:
  - Q10: test IDs may be `@AC-xxx:<slice>`; the full tag goes in the test name; each story AC needs one task with the plain `@AC-xxx` tag
  - Q11: files outside the pack's code structure pass only if they match `plan_checks.allowed_root_files` in `factory.yaml`
  - Q12: a task's BR IDs must include every BR its ACs cite, and may be empty only when they cite none; every pack BR is cited by some task
- Brief: §6 (new `plan_checks` block), §7.4 (three check rules), §7.14 (BR field wording)
- Plan: E0-S1-T1 (`plan_checks` in the example config), E0-S2-T1 (`plan_checks` in `FactoryConfig`), E0-S7-T1 (test-ID format, `null` BR field), E0-S7-T2 (three new checks), E0-S7-T3 (LeaveFlow allow-list), E3-S2-T1 test writer and E3-S2-T2 test reviewer (slice tags); Q10 to Q12 marked answered
- Recording: the Q12 rule found 7 tasks missing BRs their own ACs cite (LF-40, LF-42, LF-46, LF-47, LF-48, LF-51, LF-57); the generator now adds them. The interim check enforces all three rules: `READY`. On a broken copy (BRs removed from LF-48, a stray file on LF-3, a malformed slice tag on LF-4) it printed `NOT READY` and named each fault.
- Open questions: Q1, Q2, Q4, Q6 still open; Q7 partly answered.

---

## 2026-11-12 · Jira input one-to-one with Jira Cloud REST v3 · Plan change

- Commit: 604caa3
- Files changed: docs/decisions/0010-jira-cloud-api-recording.md (new), docs/decisions/0001, 0006, 0009, docs/factory-brief.md, docs/build-plan.md, docs/build-progress.md. Local, git-ignored: `examples/leaveflow-jira/` (new recording); deleted `examples/leaveflow-jira.json` (old shape).
- Owner's choices (asked this session): Jira Sub-task = factory task (Epic → Story → Sub-task, checklist in the ADF description); Jira Cloud REST v3.
- Confirmed from Atlassian's OpenAPI spec (`swagger-v3.v3.json`, downloaded 2026-11-12) and the ADF docs: `GET /rest/api/3/search/jql` page shape (`issues`, `isLast`, `nextPageToken`, `names`); old `/search` is being removed; `IssueLink` inward/outward meaning; `hierarchyLevel` 1/0/−1; select and labels custom field types; ADF nodes. A Task cannot be a child of a Story in real Jira, so the brief's four Jira levels were not representable. Details not confirmed from the spec are listed in decision 0010.
- Brief: §2, §3 table, §5 (`jira/` description), §6 (`jira.recording_dir`, `jira.custom_fields`), §7.4 (levels by `hierarchyLevel`), §7.14 (input rewritten as a v3 recording, with an example), §11 (smoke recording)
- Plan: E0-S7-T1 rewritten (v3 models, replay transport, plan loader); E0-S7-T2 (`--jira <recording-dir>`, broken recording fixture); E0-S7-T3 (generate the recording; decision 0009 updated); E1-S6-T3 (smoke `jira/` recording); E3-S1-T1 (`import_plan(recording_dir, …)`); Q7 partly answered; Q12 reworded
- Result: 79 issues (7 Epics, 24 Stories, 48 Sub-tasks) on 2 search pages, 152 checklist items, 88 `Blocks` links stored on both issues; same plan content and coverage as before (49/49 ACs, 41/41 BRs). File hashes are in decision 0009.
- Checks: an interim scratchpad script replayed the recording like the loader will and applied the §7.4 rules: `READY`. On a broken copy (one link side removed, an unknown AC) it printed `NOT READY` and named both faults. `factory check` does not exist yet.
- Open questions: Q10, Q11, Q12 still open; Q7 partly answered.
- Notes for E0-S7-T1: build the parser against the real recording in `examples/leaveflow-jira/`; models must ignore unknown fields; never key on issue-type or link-type names except `Blocks`.

---

## 2026-11-12 · LeaveFlow Jira plan generated early (E0-S7-T3 input) · Plan change

- Commit: d69db09
- Files changed: docs/decisions/0009-leaveflow-jira-plan.md (new), docs/build-plan.md (open questions Q10 to Q12), docs/build-progress.md. Generated `examples/leaveflow-jira.json`, which is local input and ignored by git.
- Why out of order: the owner asked for a mock Jira input for factory development and testing. The task order is unchanged, and E0-S7-T3 is **not** marked done.
- Result: 7 epics, 24 stories, 48 tasks, 152 sub-tasks; 49 of 49 ACs, each in exactly one story; 41 of 41 BRs cited; risk 18 high, 11 medium, 19 low; SHA-256 `9f033b99…7494` (full hash in decision 0009). Read from `build-input/` only; `holdout/` not opened.
- Checks: an interim scratchpad script applying the §7.4 rules printed `READY`. The first run found one cross-story file conflict (`src/server/permissions.ts`, LF-73 vs LF-127), fixed by adding a dependency. `factory check` does not exist yet.
- Open questions: Q10 (test-ID slice tags such as `@AC-017:api`), Q11 (root project files outside the `06` code structure), Q12 (empty `brIds` when the ACs cite no BR). Answers are needed by E0-S7-T1 and E0-S7-T2.
- Notes for E0-S7-T1/T2/T3: use `examples/leaveflow-jira.json` as the real-world input when writing the loader and checks; the plan's own rules decide Q10 to Q12. E0-S7-T3 then runs `factory check` on this file and fixes the file (never the pack) until `READY`, and updates decision 0009 if the hash changes.

---

## 2026-11-12 · Local development first · Plan change

- Commit: 168325e
- Files changed: docs/factory-brief.md, docs/build-plan.md, docs/build-progress.md, docs/decisions/0007-llm-proxy.md, docs/decisions/0008-local-first-deployment.md (new)
- Decision: docs/decisions/0008-local-first-deployment.md. The MVP runs on the owner's machine (Windows 11 + Docker Desktop); a VM is later and out of scope. PostgreSQL, Langfuse, and the LLM proxy run as local Docker Compose containers with ports on `127.0.0.1` only. The orchestrator runs in `host` mode (default, `uv run factory`) or `container` mode (Compose profile `container`), set by the new `runtime.orchestrator` key. `workspace_root` defaults to `./.factory-workspace`.
- Brief: §4 (replaces "one Linux VM"), §6 (`workspace_root` default, new `runtime` block, service addresses per mode), §7.13 (no VM wording; `pathlib`, Windows and Linux), §7.17 (new "Where it runs" bullet)
- Plan: E0-S1-T1 (`.env.example` localhost defaults; `factory.yaml.example` has `runtime` and the local `workspace_root`), E0-S2-T1 (`runtime.orchestrator` validation; new `workspace_root` default), E0-S4-T1 (ports on 127.0.0.1; `factory` service behind the `container` profile; host-side connectivity in "done when"), E1-S6-T1 (host-path mounts; confirm or rule out `container`-mode mounts), E5 README subtask
- Checks: n/a. Plan-only session, no code written.
- Open point: `container`-mode Docker access and host-path mapping are confirmed in E1-S6-T1. Until then `host` is the supported mode, and every E0–E3 "done when" check runs in `host` mode.
- Notes for the next task (E0-S1-T1): use `workspace_root: ./.factory-workspace` and `runtime.orchestrator: host` in `factory.yaml.example`; `.env.example` uses `localhost` addresses.

---

## 2026-11-12 · Jira input, RPI with critique gate, OpenHands agents, model tiers · Plan change

- Commit: 0db3d6f
- Files changed: docs/factory-brief.md, docs/build-plan.md, docs/build-progress.md, docs/decisions/0001–0007, .gitignore (new; ignores `examples/`)
- LLM proxy (decision 0007): brief §4, §6 (env vars, `llm_proxy` block), §7.7 (network), §7.16, new §7.17, §8, §9; plan E0-S2-T1 (proxy env vars; factory never reads `ANTHROPIC_API_KEY`), E0-S4-T1 (adds `llm-proxy` service and `builder-net`), E1-S2-T2 (renamed "OpenHandsAgentRunner and proxy session keys"; now depends on E0-S4-T1), E1-S5-T2 (network guard allows the proxy)
- Checks: n/a — plan-only session, no code written
- Decisions:
  - docs/decisions/0001-jira-plan-input.md — Jira plan is the work input; replaces the whole-run planner; file mode only in the MVP; factory → Jira one-way tracking
  - docs/decisions/0002-rpi-and-critique-gate.md — per-task research → plan → critique gate (pass/revise/block) → implement → test runner; risk tiers with owner plan approval; retry ladder
  - docs/decisions/0003-openhands-agent-sdk.md — every agent on the OpenHands Software Agent SDK; `claude-agent-sdk` removed; guards rebuilt on SDK mechanisms
  - docs/decisions/0004-model-tiers.md — strong `claude-opus-5-5` (critic, test reviewer), moderate `claude-sonnet-5-5`, cheap `claude-haiku-5-5` (implementation, fix); moderate on the re-plan attempt
  - docs/decisions/0005-escalation-on-github.md — escalations, plan approvals, go/no-go on GitHub issues only
  - docs/decisions/0006-pack-path-and-examples.md — nested pack path confirmed (answers Q3); `examples/` not committed and ignored
  - docs/decisions/0007-llm-proxy.md — every model request goes through a self-hosted LLM proxy; per-session spend-limited keys; real key only in the proxy (answers Q8)
- Issues found: the previous status table's task counts were wrong (E0 had 10 tasks, E1 14, E4 10, E5 5, not 9/11/9/6). Corrected above from the plan headings.
- Open questions:
  - Q6: `task_budget_usd` and each tier's `max_turns` (needed before E2 ends; propose from measured smoke-run costs)
  - Q7: live Jira mapping (out of MVP scope)
  - Q8: answered — every model request goes through a self-hosted LLM proxy (docs/decisions/0007-llm-proxy.md)
  - Q9: answered — LiteLLM Proxy (docs/decisions/0007)
  - Q1, Q2, Q4 still open; Q3 answered; Q5 superseded
- OpenHands API: a preliminary check against the docs and `main` source is recorded in docs/decisions/0003 (guards via `PreToolUse` hooks with exit code 2; structured output via `FinishTool` `response_schema`; cost via `llm.metrics` with custom per-token prices; `DockerWorkspace` volumes). E1-S2-T2 must re-confirm against the pinned version; effort passthrough and turn-limit behaviour must be tested.
- Notes for the next task (E0-S1-T1):
  - `.gitignore` already exists with `examples/`; extend it, do not replace it.
  - Pin `openhands-sdk` (latest 1.x; 1.62.0 at time of writing, requires Python ≥ 3.12) instead of `claude-agent-sdk`. Confirm the exact version from PyPI and record it.
  - `factory.yaml.example` must include the new `jira`, `models`, `critique`, and `limits.task_budget_usd` blocks from §6, and a placeholder `pack_path` matching the §6 config template.
  - Source tree adds `src/factory/jira/` and `src/factory/rpi/` (§5).
  - Planned decision records in tasks now say `NNNN-…` (next free number), because 0001–0006 are taken.
- Summary of changes:
  - `docs/factory-brief.md`: intro; §1 rule 4; §2 (Jira plan input, nested pack path, `examples/` not committed); §3 (stage 3 Jira import, stage 4 per test plan, stage 5 RPI, Jira tracking); §4 (OpenHands SDK); §5 (`jira/`, `rpi/`, guards); §6 (`jira`, `models`, `critique`, `task_budget_usd`); §7.2 (`plan_reviews`, Jira keys); §7.4 (levels from Jira, risk, drift handling); §7.5 (step bundles); §7.6 (roles: researcher, planner per task, critic, implementation); §7.7 (guards via OpenHands, test-run guard); §7.10 (critique rows, plan approvals, GitHub-only); §7.11 (cost per role/tier); §7.13 (`rpi/`, `jira/` dirs); new §7.14 Jira plan input and tracking, §7.15 RPI, §7.16 model tiers and cost; §8 (two new rules); §11 (OpenHands runner, smoke Jira plan); §12.3 (E0–E3 done criteria)
  - `docs/build-plan.md`:
    - **New:** E0-S7-T1 Jira plan schema and loader; E0-S7-T2 plan checks and `factory check --jira` (moved from old E3-S1-T2); E0-S7-T3 generate LeaveFlow Jira plan; E1-S6-T2 RPI chain with critique gate; E2-S7-T1 Jira status writer; E3-S1-T1 Jira plan import (replaces planner session); E3-S4-T1..T4 researcher, planner, critic, implementation sessions
    - **Removed:** old E3-S1-T1 planner session, old E3-S1-T2 plan checks (moved to E0-S7-T2)
    - **Renumbered:** old E1-S6-T2 → E1-S6-T3; old E3-S4/S5/S6 → E3-S5/S6/S7
    - **Updated:** E0-S1-T1, E0-S2-T1, E0-S3-T1, E0-S3-T2 (ten tables), E0-S5-T1, E1-S1-T2, E1-S2-T1, E1-S2-T2 (OpenHandsAgentRunner), E1-S3-T1, E1-S4-T1, E1-S5-T1, E1-S5-T2 (guards), E1-S6-T1 (workspace + test runner), E1-S8-T1, E2-S1-T2, E2-S2-T1, E2-S4-T1..T3 (plan approvals), E2-S6-T1, E3-S2-T1/T2, E3-S5-T1/T2, E3-S6-T1, E3-S7-T1/T2 (FT-04/05/06 subtasks), E4-S1-T1, E4-S2-T1, E4-S3-T1, E4-S6-T1, E5-S3-T1; coverage table; open questions

## 2026-11-07 · Brief update §7.13 Directories · Plan change

- Commit: f6ea2c6
- Files changed: docs/factory-brief.md, docs/build-plan.md
- Checks: n/a — plan-only session
- Decisions: none
- Issues found: none
- Open questions: none
- Notes for the next task: §7.13 adds `workspace_root`, `app_default_branch`, and three builder container mount points (`/workspace`, `/pack`, `/bundle`). E0-S2-T1 must include `workspace_root` path helpers. E0-S1-T1 must add `runs/` and `.factory-workspace/` to `.gitignore`.
- Summary of changes:
  - `docs/factory-brief.md` §6: added `app_default_branch` and `workspace_root` to factory.yaml template
  - `docs/factory-brief.md` §7.10: dry-run path updated to `<workspace_root>/runs/<run-id>/github/`
  - `docs/factory-brief.md` §7.13: new section added (directories, mount rules, cleanup, local-dev override)
  - `docs/build-plan.md` — 13 tasks updated (no new tasks added):
    - **E0-S1-T1**: `.gitignore` now covers `runs/` and `.factory-workspace/`; `factory.yaml.example` includes new fields; brief sections +7.13
    - **E0-S2-T1**: `FactoryConfig` includes `app_default_branch` and `workspace_root`; exposes workspace path helpers; brief sections +7.13
    - **E1-S4-T1**: bundle path uses `config.bundles_dir()`; brief sections +7.13; depends on E0-S2-T1 added
    - **E1-S5-T1**: three mount points declared; WORKDIR documented as app repo root; brief sections +7.13
    - **E1-S5-T2**: path checking uses `/workspace` with symlink resolution; brief sections +7.13
    - **E1-S6-T1**: worktree at `<workspace_root>/worktrees/<run-id>/<story-id>/`; added app clone and pack snapshot subtasks; brief sections +7.13
    - **E2-S4-T1**: dry-run path uses `<workspace_root>/runs/<run-id>/github/issues/`; brief sections +7.13
    - **E2-S4-T3**: dry-run file watch uses workspace path; brief sections +7.13
    - **E3-S6-T2** (renamed to "PR creation, merging, and worktree cleanup"): cleanup subtask added; dry-run PR path uses workspace_root; brief sections +7.13
    - **E4-S1-T1**: staging results stored under workspace `reports/`; brief sections +7.13
    - **E4-S2-T1**: verifier mounts `holdout/<pack-sha>/` and `verifier/<run-id>/`; no worktree mount; brief sections +7.13
    - **E4-S3-T1**: evidence paths use workspace helpers; also written to app repo `evidence/`; brief sections +7.13
    - **E4-S4-T1**: dry-run release issue path uses workspace_root; brief sections +7.13
    - **E4-S6-T1**: retro file and pack change PRs use workspace paths; brief sections +7.13

## 2026-11-07 · Planning session · Plan drafted · Plan change

- Commit: 5bc4063
- Files changed: docs/factory-brief.md, CLAUDE.md, .claude/settings.json, scripts/session_start.py, docs/build-plan.md, docs/build-progress.md
- Checks: n/a — planning session only, no code written
- Decisions: none yet
- Issues found: none
- Open questions (require answers before the listed epic):
  - Q1: Does waiting for a human (escalation, go/no-go) count toward `run_hours`? (needed before E2)
  - Q2: What should `reminder_hours` default to? (needed before E2)
  - Q3: Is `examples/leaveflow-input-pack/leaveflow-input-pack/` the correct (double-nested) pack path? (needed before E0-S5)
  - Q4: Is `task_target_minutes: 45` a hard limit or a planning guideline only? (needed before E0-S2)
  - Q5: Does `claude-agent-sdk` 0.2 shell out to the `claude` CLI, or use the Anthropic API directly? (needed before E1-S2)
- Notes for the next task: E0-S1-T1 creates pyproject.toml and the directory skeleton. The pack path is likely `examples/leaveflow-input-pack/leaveflow-input-pack/` based on the actual filesystem layout — confirm Q3 before E0-S5.
