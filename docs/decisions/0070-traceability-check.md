# 0070 · Traceability check

- Date: 2026-11-17
- Status: Accepted (Claude's design inside brief §3, §7.4, §10 and the build plan's E3-S6-T1; every item is "flag if wrong", decision 0056)
- Task: E3-S6-T1
- Brief sections: 7.4, 10 (the plan entry says "13-definition-of-done"; the definition of done is §10)
- Builds on: decisions 0011 (test IDs), 0033 (test names), 0060 (run plan), 0061 (test writer commit), 0063 (test lock), 0067 (task commits), 0069 (fix commits)

## Context

Stage 6 runs "CI, traceability check, reviewer session" (§3) before a story merges. The plan asks for a script that checks every code change maps to a story and every AC in the plan has at least one passing test. Every factory commit on a story branch already starts with a Jira key (decisions 0061, 0067, 0069).

## Decision

1. **Code.** `factory.checks.traceability`: `check_traceability(repo, plan, results, *, base, head="HEAD", story_key=None, test_paths=DEFAULT_TEST_PATHS)` → `TraceabilityReport` (`ok`, `passing_acs`, `missing_acs`, `not_passing_acs`, `unlinked_commits`, `linked_commits`, `acs`, `problems()`, `to_json()`). Parts: `read_commits`, `read_test_files`, `link_commits`, `trace_acs`, `results_from_runs`. Errors: `TraceabilityError`. It takes a `JiraPlan`, not a `RunPlan`, and is not exported from `factory.checks`: the importer imports `factory.checks`, so the reverse import would be a cycle.
2. **Script.** `python -m factory.checks.traceability --repo <worktree> --base <ref> --plan <run>/plan/plan.json [--story KEY] [--results tests-*.json ...] [--test-path P] [--json]`. Prints `TRACEABLE` (exit 0) or `NOT TRACEABLE` plus one line per problem (exit 1); bad input exits 2. Not added to the `factory` CLI: E3-S7-T2's merge calls the function.
3. **Commits.** Every commit in `base..head` that changes a file must have a subject whose **first word** is a Jira key of the plan: the story key or one of its tasks' keys. With `story_key` set the key must belong to that story. No key, an unknown key, or another story's key → `UnlinkedCommit` with the reason. A key later in the subject does not count, and neither do IDs in the body (`Cites: AC-001` looks like a Jira key). A commit that changes no file is skipped. A merge commit's files are its changes against its first parent.
4. **ACs.** The ACs are those the story's tasks list (every task's with no `story_key`), in plan order. An AC is `missing` when no test file at `head` carries `@AC-xxx` (a slice tag `@AC-xxx:<slice>` counts; `@AC-0031` does not count for `AC-003`), `not_passing` when none of its test IDs (`@AC-xxx` or any slice) has `pass` in the results, else `passing`. One passing test is enough, as the plan says; that every test passes is the merge's own test check.
5. **Read from `head`.** Test files are read from the `head` commit with `git ls-tree`/`git show`, not from the working tree, so the check judges what would be merged.
6. **Results are an input.** `results` maps test IDs to `pass`/`fail`. `results_from_runs` merges `TestRunResult.to_json()` files (or a plain ID → result map), later runs winning. Which test run counts at the merge is E3-S7-T2's choice.
7. **For the evidence pack.** Each `AcTrace` also lists the linked commits of the tasks that list the AC, so E4-S3's table can go requirement → AC → commit → test result.

## Not done here

- Calling the check from the merge (E3-S7-T2) and choosing the base (`merge_base(app_default_branch, HEAD)`) and the results there.
- Requirement (BR) rows of the evidence table (E4-S3).
