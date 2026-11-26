# 0088 · Running the hidden scenarios and reopening stories

- Date: 2026-11-26
- Status: Accepted (the owner chose the two options marked below; Claude chose the details, flag if wrong)
- Task: E4-S2-T2 (hidden scenario runner and story reopening)
- Brief sections: 7.9
- Changes: new `factory.yaml` keys `verifier.staging_url`, `verifier.network`, `verifier.timeout_seconds`; new story status `needs_rebuild` (migration 0007); verifier image mount points `/verifier/runner` and `/verifier/results`

## Context

Brief §7.9: "When a scenario fails, report only its ID, the expected result, and the actual result. Reopen the stories linked through the map. Builders never see scenario text." Decision 0087 left two gaps for this task: where the tests get the staging address (`STAGING_URL`), and which network the test run joins. `builder-net` reaches only the LLM proxy, so it cannot be that network.

## Decision

1. **Staging address (owner's choice).** New config key `verifier.staging_url`. It is not a secret. The factory hands it to the tests as `STAGING_URL`, passed as `--env STAGING_URL` with its value only in the `docker` process's environment, never in the arguments. If it is not set, `verify_hidden_scenarios` raises `ScenarioUnavailableError` (`STUCK-PERMISSION`) and nothing runs.
2. **Network (owner's choice).** New optional `verifier.network`. When it is left out, the run uses `staging.network`, and with no `staging` section it uses `none`. `builder-net` is refused when the config is loaded.
3. **Expected and actual come from the failed comparison.** *Claude: the factory's own pytest runner, `src/factory/release/holdout_pytest.py`, records for each test its outcome and, from `pytest_assertrepr_compare`, the two sides of the first failed `assert` comparison: left = actual, right = expected. The writer's prompt now asks for `assert actual == expected`. It never records an assertion message, exception message, captured output, or traceback. A failure that is not a comparison reports expected `passed` and actual `<outcome>: <ExceptionClass>`, for example `error: ConnectionError`. Values are cut to 200 characters. Flag if wrong.*
4. **The runner is standalone.** *Claude: it imports only the standard library and pytest, because the image's app-tools Python (which has pytest 9.2.0) lacks the factory package. The orchestrator copies it to `verifier/<run>/scenarios/runner/` for each run, so the image does not need a rebuild when it changes. It runs as `python -I -B ... --continue-on-collection-errors -p no:cacheprovider`, so a test file that fails to import marks only its own scenarios `not run`. Flag if wrong.*
5. **The container.** `scenario_docker_args`: user `10002:10002`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, tmpfs `/tmp` and HOME, and exactly three mounts: `/verifier/tests` (read-only), `/verifier/runner` (read-only), and `/verifier/results` = `verifier/<run>/scenarios/<label>/` (writable). *Claude: the test run does not mount `/holdout`, `/api-contract`, or a bundle, because the tests need none of them. The notes from E4-S2-T1 said "mount `verifier/<run>/`"; only these subfolders are mounted. Flag if wrong.* Docker exit 125, a timeout, or a missing or invalid `outcomes.json` raise `ScenarioUnavailableError` (`STUCK-PERMISSION`). A run that cannot run is never reported as a failed scenario.
6. **Per-scenario results.** `scenario_results`: a scenario passes only if every one of its mapped tests ran and passed, including every parametrized case. Skipped and xfail count as not passed, and a mapped test that is missing counts as `not run`. *Claude: on the host, an expected or actual value that repeats `LEAK_WORDS` (6) words of any scenario's text is replaced with `(withheld: repeats scenario text)`. Flag if wrong.* `ScenarioResult.failure()` = `{hs_id, expected, actual}` only.
7. **Reopening.** `reopen_stories`: failed HS IDs → their ACs (from the map) → every story with a task that cites one of them (from the plan) → `stories.status = needs_rebuild`. *Claude: an `escalated` story is left as it is (`skipped`), because it is waiting for the owner's answer. A story already `needs_rebuild` is not changed again and gets no second event. ACs that no task cites are listed in `unmapped_acs`. Flag if wrong.* Only the status changes. The story's tests, their commit, and `runs/<run>/tests/<story>/lock.json` are left alone, so the rebuild runs against the same locked tests. Each newly reopened story gets one `story_reopened` event `{story, hs_ids, ac_ids}`, with IDs only. Re-running the builders on a `needs_rebuild` story is stage 7's node (later tasks).
8. **Stage 7's check.** `verify_hidden_scenarios(config, run_id, pack_sha, plan, session_factory, *, label, executor=, on_event=)` runs the tests, reopens the stories, and writes `runs/<run>/reports/hidden-scenarios/<label>.json` (`factory-hidden-scenarios/1`: each scenario's `{hs_id, expected, actual, passed}`, the failures, and the reopened stories; no test names, files, or text). It then emits `hidden_scenarios_passed` or `hidden_scenarios_failed`. *Claude: `label` names the run (for example the staging digest's first 12 characters). A saved report under the same label is returned without running again. The report sits under `runs/`, where evidence (E4-S3) collects it, because it holds nothing that is secret. The raw outcomes and log stay under `verifier/<run>/scenarios/`. Flag if wrong.*
9. **Status value.** `StoryStatus.NEEDS_REBUILD = "needs_rebuild"` and `StoryStatusValue` include it. Migration 0007 widens `stories.status` to `VARCHAR(13)` and replaces `ck_stories_story_status`. Its downgrade sets `needs_rebuild` rows to `ready`.

## Checked

- pytest 9.2.0 (the dev environment's version, the same as the image's): `pytest.main(args, plugins=[obj])`, `hookimpl(wrapper=True)` on `pytest_runtest_call` and `pytest_runtest_makereport` (`call.excinfo.type`), and `pytest_assertrepr_compare(op, left, right)`, which is called only for a failed comparison. All of these are exercised by `tests/unit/test_verifier.py` and in the real image.

## Consequences

- The owner sets `verifier.staging_url`, and `verifier.network` when staging is not reached through `staging.network`.
- E4-S2-T3 (FT-11) and stage 7's node call `verify_hidden_scenarios`, then rebuild the `needs_rebuild` stories.
