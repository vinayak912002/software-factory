# 0011 · Plan check rules: test-ID slices, root project files, BR IDs

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 6, 7.4, 7.14, 7.15
- Answers: open questions Q10, Q11, Q12

## Context

Generating the LeaveFlow Jira recording (decision 0009) exposed three gaps between our plan rules and what a real pack needs. Each one is explained in the owner discussion of 2026-11-12 and summarised here.

## Decision

### Q10: test-ID slices

- A task's test IDs are tags of the form `@AC-xxx` or `@AC-xxx:<slice>`, where `<slice>` is lowercase letters, digits, or hyphens (for example `unit`, `api`, `data`, `healthz`).
- `@AC-xxx` selects every test for the AC. `@AC-xxx:<slice>` selects only the tests carrying that slice tag.
- The test writer puts the full tag in the test name, for example `@AC-001:api valid user receives a session cookie`. The plain `@AC-001` filter still matches it, so the pack's rule "every AC has a test with its ID in the name" still holds.
- Every slice tag a task lists must refer to one of that task's ACs.
- For every AC of a story, at least one of the story's tasks must list the plain `@AC-xxx` tag. That task proves the AC is done.
- The test writer receives every task's test IDs in its bundle and writes at least one test for each slice tag; the test reviewer rejects tests that leave a listed slice tag with no test.

**Why:** an early task in a story cannot pass the story's full AC tests, because later tasks are still missing. Without slices, it would fail three times and escalate with `STUCK-RETRY-LIMIT` through no fault of its own.

### Q11: root project files

- A task's file passes the "fits the code structure" check if it is under a folder in the pack's code structure **or** matches a glob in `plan_checks.allowed_root_files` in `factory.yaml`.
- The list is configuration, not factory code, so each pack's stack sets its own. Anything matching neither still fails the readiness check.
- For LeaveFlow: `package.json`, `package-lock.json`, `tsconfig.json`, `eslint.config.mjs`, `next.config.ts`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `Caddyfile`, `.env.example`, `.github/workflows/*.yml`, `scripts/*.sh`. Each is needed by a pack document (06, 09, 11, 12, 14, 16).
- Tasks still never list files under `tests/`, which the test writer owns and a hook locks.

**Why:** pack documents require these files, but the code-structure list in `06-technical-design.md` names only source folders. Without them the app could not be installed, linted, built, containerised, or released.

### Q12: BR IDs on a task

- A task's BR IDs must include **every BR cited by its ACs** in the pack's acceptance criteria, plus any BR the task enforces directly (for example BR-40 audit entries in service tasks). This is checked in code.
- The list may be empty only when none of the task's ACs cite a BR. In the Jira recording an empty labels field is `null`.
- Every BR in the pack must be cited by at least one task. This is a readiness check failure if broken, not a drift finding.
- Every task still has at least one AC ID.

**Why:** 14 LeaveFlow ACs cite no BR, so "non-empty BR IDs" would force invented links, which the pack forbids. The new rule is also stricter where it matters: when applied, it found 7 LeaveFlow tasks missing BRs their own ACs cite (for example LF-48 lacked BR-24, BR-25, BR-28, and BR-29). These were fixed in the recording.

## Effect on the LeaveFlow recording

Regenerated with the BRs each task's ACs cite. The interim check enforces all three rules and prints `READY`. On a broken copy (BRs removed from LF-48, a file `random/notes.txt` added to LF-3, a malformed slice tag on LF-4) it prints `NOT READY` and names each fault. New hashes are in decision 0009.
