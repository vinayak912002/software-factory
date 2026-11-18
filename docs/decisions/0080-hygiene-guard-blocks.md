# 0080 · Hygiene guard blocks do not stop a task

- Date: 2026-11-18
- Status: Accepted (owner chose the rule list)
- Task: E3-S7-T2 (real-agent smoke build)
- Brief sections: 7.7, 7.10
- Changes: decision 0044's "any guard block stops the task" (`from_guard_blocks`)

## Context

In real run `1414452b`, the test writer ran `cd /workspace && python -c "import pytest ..."`. The edit guard blocked it under `cd-outside-subshell`. Nothing happened, the model went on and finished, but the block alone escalated the story `STUCK-POLICY` after one session, with no round to fix its test tags. §7.10's hook-block row is about real needs ("new package, service, or permission"). This rule is terminal hygiene.

## Decision (owner)

`stop_codes.HYGIENE_GUARD_RULES = {"cd-outside-subshell", "test-run"}`. `from_guard_blocks` leaves blocks with these rules out:

- A session whose only blocks are hygiene blocks is not stopped. Its normal checks still apply: the story test check, the plan's files, the test run, and the reviews.
- When other blocks remain, the stop is as before (`STUCK-SAFETY` for secrets, else `STUCK-POLICY`), and its details list only the non-hygiene blocks.
- Every block is still written as a `guard_blocked` event, and the model saw the guard's message.

Still escalating, unchanged:

- package: `package-install`, `apt-get`;
- network: `host-not-allowed`, `network-tool`, `inline-socket`, `url-without-scheme`, `git-remote`, `ls-remote`, `ssh-keyscan`;
- secrets: `secret-file`, `env-dump`, `env-file`, `process-environ`;
- out-of-scope edits: `outside-workspace`, `outside-plan`, `tests-locked`, `dynamic-path`;
- git internals: `git-dir`, `read-tree`, `update-index`, `filter-branch`, `cherry-pick`;
- commands the guard cannot parse: `unreadable-command`, `unreadable-patch`.

A test checks that the two names are the rules the guards actually emit for `cd …` and a test run.
