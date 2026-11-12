# 0009 · LeaveFlow Jira plan (recording)

- Date: 2026-11-12
- Status: Accepted (owner asked for it); generated ahead of plan order
- Task: E0-S7-T3 (file generated early; its `factory check` "done when" waits for E0-S7-T1 and E0-S7-T2)
- Brief sections: 2, 7.4, 7.14

## What was generated

`examples/leaveflow-jira/`, a Jira Cloud REST v3 recording (`factory-jira-recording/1`, decision 0010), written from `build-input/` only (`holdout/` was not opened). `examples/` is ignored by git (decision 0006), so the files are not committed and this record identifies them. It replaces the first version, `examples/leaveflow-jira.json` in the `factory-jira-plan/1` shape (SHA-256 `9f033b99…7494`), which has been deleted. The plan content is unchanged; only its shape and keys changed.

| File | SHA-256 |
|---|---|
| `recording.json` | `9c016923b15cc94a57a57b1cc6eb9582e3352d9e2e8e7d4c41ff475f95d778d1` |
| `field.json` | `503844844e2254a4e86af86e2bcafbdaf4de77d4199c2db611f8aeb4d6f2a8c9` |
| `issueLinkType.json` | `f8cbc6585313be489129e952300e10032317df6e3436eaeb487cd2bdba2c25f4` |
| `search-jql-page-1.json` | `349277e37c88dcee224ce5e03d7f28e1370d823e9b75ce4a15fcc6fba41b8a51` |
| `search-jql-page-2.json` | `12b6bb8e713226dec49fb98ece023f2b50eff2836b4055916a3cf1a3d168a939` |

- Jira issues: 79 (keys `LF-1` to `LF-79`): 7 Epics, 24 Stories, 48 Sub-tasks (the factory tasks), on 2 search pages of up to 50
- Checklist items (factory subtasks): 152, as ADF bullet lists in the sub-task descriptions
- Dependencies: 88 `Blocks` links, each stored on both issues
- Risk: 18 high, 11 medium, 19 low
- Coverage: 49 of 49 ACs, each in exactly one story; 41 of 41 BRs cited by at least one task

| Epic | Stories |
|---|---|
| Platform foundation | Project scaffold, health routes, and runtime · API wrapper and test-only routes · Email outbox and delivery |
| Accounts and access | Sign-in and sessions · Invitations and password reset · Audit log |
| Leave rules | Working days and request validation · Entitlement formulas |
| Leave requests and balances | Holiday management · Balances and dashboard · Submit requests and reserve balance · Request form and preview · Approvals · Cancellation · Team calendar and absence warning |
| Scheduled jobs | Pending sweep · Year-boundary jobs |
| Administration | User administration · Balance adjustments · Deactivation · Leave report |
| Hardening | Permissions and visibility · Notification coverage · Screen states and accessibility |

## Interim check

`factory check` does not exist yet. A temporary script replayed the recording the way the loader will (following `nextPageToken`, resolving custom fields by name, mapping `hierarchyLevel`), checked that every link is stored on both issues, applied the §7.4 rules plus extra checks, and printed `READY`. On a deliberately broken copy (one link side removed, an unknown AC) it printed `NOT READY` and named both faults:

- hierarchy and issue types; only Tasks carry a `factory` block
- every task has a layer, 1 to 8 files, AC IDs, test IDs, and a risk value; dependencies form a DAG
- every AC and BR ID exists in the pack; every AC is in exactly one story
- no task lists a file under `tests/` (tests are locked and written by the test writer)
- every story has tasks carrying the full `@AC-xxx` tag for each of its ACs
- two tasks in different stories that edit the same file always have a dependency path between them, so parallel stories do not conflict. In particular, all `prisma/schema.prisma` changes form one chain, so migration numbers `0001` to `0007` match their order.

E0-S7-T3 is done only when `uv run factory check … --jira examples/leaveflow-jira` prints `READY` with zero drift findings.

## Conventions this file relies on (Q10 to Q12, answered in decision 0011)

All three were accepted on 2026-11-12. Applying the Q12 rule added the BRs that 7 tasks' ACs cite (LF-40, LF-42, LF-46, LF-47, LF-48, LF-51, LF-57), which changed both search pages' hashes above.

1. **Test-ID slices (Q10).** `@AC-017` selects every test for the AC. `@AC-017:api` selects only one slice (`unit`, `api`, `data`, or a named slice such as `healthz`). The test writer must put the slice tag in the test name (for example `@AC-017:api rejects insufficient balance`), so the plain `@AC-017` filter still matches it. Without slices, an early task in a story could never pass its test IDs, because the story's AC tests need later tasks too.
2. **Project files outside the code structure (Q11).** `06-technical-design.md` lists only `src/…`, `prisma/`, `tests/…`, and `docs/decisions/`. The pack also requires files outside these folders: `package.json`, `package-lock.json`, `tsconfig.json`, `eslint.config.mjs`, `next.config.ts`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `Caddyfile`, `.env.example`, `.github/workflows/*.yml`, and `scripts/release-metrics.sh` (06, 12, 14, 16). Fourteen files in 5 tasks fall here. The plan check in E0-S7-T2 must either allow root project files or fail this file.
3. **Empty BR IDs (Q12).** The plan used to say every task has non-empty `brIds`, but 14 ACs cite no BR (AC-001 to AC-005, AC-041 to AC-049). Seventeen tasks therefore have the Business rules field set to `null`, which is how Jira returns an empty labels field. Proposed rule: `brIds` lists every BR linked to the task's ACs, plus the rules the task enforces, and may be empty only when none apply.

## Risk per task

Rule from E0-S7-T3: `high` for tasks touching authentication, permissions, security rules, or database migrations.

| Key | Task | Risk | Reason |
|---|---|---|---|
| LF-3 | Project scaffold and health route | low | Project scaffold |
| LF-4 | Database client, Clock service, and readiness route | medium | Shared runtime code (database client, Clock); no auth or migration |
| LF-5 | Container image, worker entry, and local Compose | medium | Build and runtime config; no auth or migration |
| LF-6 | CI, release, and availability workflows | medium | Build and runtime config; no auth or migration |
| LF-8 | withApi wrapper, error map, and logging | high | Security: origin check, headers, error mapping |
| LF-9 | Test-only routes | high | Security: routes must return 404 outside test |
| LF-11 | Email outbox schema and enqueue | high | Database migration |
| LF-12 | Outbox delivery worker with retries | medium | Scheduled or background work; repeat safety |
| LF-15 | Users, sessions, and auth token schema with fixtures | high | Database migration |
| LF-16 | Sign-in service, sessions, and auth routes | high | Authentication and sessions |
| LF-17 | Sign-in screen and app shell | low | UI only; no permission logic |
| LF-19 | Invite and reset tokens with auth routes | high | Authentication tokens and passwords |
| LF-20 | Forgot, reset, and set-password screens | low | UI only; no permission logic |
| LF-22 | Audit log schema, trigger, and record service | high | Database migration |
| LF-23 | Audit log route and screen | medium | HR-only data screen; permission check reused, not new |
| LF-26 | Working-day counting and notice dates | low | Pure domain rules |
| LF-27 | Date, notice, and booking-window rules | low | Pure domain rules |
| LF-28 | Overlap, reason, portion, and request-limit rules | low | Pure domain rules |
| LF-30 | Entitlement, availability, and carry-forward formulas | low | Pure domain rules |
| LF-33 | Holiday schema, service, and routes | high | Database migration |
| LF-34 | Holiday admin screen | low | UI only; no permission logic |
| LF-36 | Balance schema, provisioning helper, and fixtures | high | Database migration |
| LF-37 | Balances service and /me/balances | medium | Transactions or concurrency; no auth or migration |
| LF-38 | Dashboard balance cards and upcoming leave | low | UI only; no permission logic |
| LF-40 | Leave request schema and repositories | high | Database migration |
| LF-41 | Initial routing rule | low | Pure domain rules |
| LF-42 | Submit service with balance lock and request routes | medium | Transactions or concurrency; no auth or migration |
| LF-44 | Preview route and new-request screen | low | UI only; no permission logic |
| LF-46 | Request state transitions | low | Pure domain rules |
| LF-47 | Approve and reject service and routes | high | Permissions: who may decide a request |
| LF-48 | Approvals queue and request detail screens | low | UI only; no permission logic |
| LF-50 | Cancellation rules, service, and route | high | Permissions: HR cancels other users' requests |
| LF-51 | My requests list with cancel action | low | UI only; no permission logic |
| LF-53 | Team calendar and absence warning services | high | Permissions: leave-type visibility |
| LF-54 | Team calendar screen and warning banner | low | UI only; no permission logic |
| LF-57 | Job runs table and scheduler registration | high | Database migration |
| LF-58 | Pending sweep reminders and escalation | medium | Scheduled or background work; repeat safety |
| LF-60 | Provision-next-year, year-rollover, and purge-sessions jobs | medium | Scheduled or background work; repeat safety |
| LF-63 | User create and update with reporting-line rules | high | Permissions: roles, reporting lines, HR coverage |
| LF-64 | Users admin screen | low | UI only; no permission logic |
| LF-66 | Balance adjustment service, route, and dialog | high | Permissions: HR may not adjust own balance |
| LF-68 | Deactivate user service and route | high | Security: ends sessions and access |
| LF-69 | Deactivate action in the users screen | low | UI only; no permission logic |
| LF-71 | CSV leave report service, route, and screen | medium | CSV formula protection and streaming; reuses existing HR route checks |
| LF-74 | Server-side permission review across all routes | high | Permissions across every route |
| LF-76 | Notification events and recipients | medium | Recipient rules for every event; no auth or migration |
| LF-78 | Loading, empty, and error states on every screen | low | UI only; no permission logic |
| LF-79 | Accessibility and 360 px layout fixes | low | UI only; no permission logic |

## Regenerating

The generator and checker are saved in `tools/jira_mock/` (see its README). Regenerating from them reproduces the files above byte for byte; this was verified on 2026-11-12. After any change, update the hashes here.
