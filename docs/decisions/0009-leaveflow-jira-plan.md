# 0009 · LeaveFlow Jira plan file

- Date: 2026-11-12
- Status: Accepted (owner asked for it); generated ahead of plan order
- Task: E0-S7-T3 (file generated early; its `factory check` "done when" waits for E0-S7-T1 and E0-S7-T2)
- Brief sections: 2, 7.4, 7.14

## What was generated

`examples/leaveflow-jira.json`, in `factory-jira-plan/1` format, written from `build-input/` only (`holdout/` was not opened). `examples/` is ignored by git (decision 0006), so the file is not committed and this record identifies it.

- SHA-256: `9f033b99265ce489c12ba6ce7f1f2a8b3a5c329c0cff614b1e77a2dc92ae7494`
- Issues: 231 in total: 7 epics, 24 stories, 48 tasks, 152 sub-tasks (keys `LF-1` to `LF-231`)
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

`factory check` does not exist yet. A temporary script applied the §7.4 rules plus extra checks, and printed `READY`:

- hierarchy and issue types; only Tasks carry a `factory` block
- every task has a layer, 1 to 8 files, AC IDs, test IDs, and a risk value; dependencies form a DAG
- every AC and BR ID exists in the pack; every AC is in exactly one story
- no task lists a file under `tests/` (tests are locked and written by the test writer)
- every story has tasks carrying the full `@AC-xxx` tag for each of its ACs
- two tasks in different stories that edit the same file always have a dependency path between them, so parallel stories do not conflict. In particular, all `prisma/schema.prisma` changes form one chain, so migration numbers `0001` to `0007` match their order.

E0-S7-T3 is done only when `uv run factory check … --jira examples/leaveflow-jira.json` prints `READY` with zero drift findings.

## Conventions this file relies on (open questions Q10 to Q12)

1. **Test-ID slices (Q10).** `@AC-017` selects every test for the AC. `@AC-017:api` selects only one slice (`unit`, `api`, `data`, or a named slice such as `healthz`). The test writer must put the slice tag in the test name (for example `@AC-017:api rejects insufficient balance`), so the plain `@AC-017` filter still matches it. Without slices, an early task in a story could never pass its test IDs, because the story's AC tests need later tasks too.
2. **Project files outside the code structure (Q11).** `06-technical-design.md` lists only `src/…`, `prisma/`, `tests/…`, and `docs/decisions/`. The pack also requires files outside these folders: `package.json`, `package-lock.json`, `tsconfig.json`, `eslint.config.mjs`, `next.config.ts`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `Caddyfile`, `.env.example`, `.github/workflows/*.yml`, and `scripts/release-metrics.sh` (06, 12, 14, 16). Fourteen files in 5 tasks fall here. The plan check in E0-S7-T2 must either allow root project files or fail this file.
3. **Empty `brIds` (Q12).** E0-S7-T1 says every task has non-empty `brIds`, but 14 ACs cite no BR (AC-001 to AC-005, AC-041 to AC-049). Seventeen tasks therefore have `brIds: []`. Proposed rule: `brIds` lists every BR linked to the task's ACs, plus the rules the task enforces, and may be empty only when none apply.

## Risk per task

Rule from E0-S7-T3: `high` for tasks touching authentication, permissions, security rules, or database migrations.

| Key | Task | Risk | Reason |
|---|---|---|---|
| LF-3 | Project scaffold and health route | low | Project scaffold |
| LF-8 | Database client, Clock service, and readiness route | medium | Shared runtime code (database client, Clock); no auth or migration |
| LF-12 | Container image, worker entry, and local Compose | medium | Build and runtime config; no auth or migration |
| LF-16 | CI, release, and availability workflows | medium | Build and runtime config; no auth or migration |
| LF-22 | withApi wrapper, error map, and logging | high | Security: origin check, headers, error mapping |
| LF-27 | Test-only routes | high | Security: routes must return 404 outside test |
| LF-33 | Email outbox schema and enqueue | high | Database migration |
| LF-37 | Outbox delivery worker with retries | medium | Scheduled or background work; repeat safety |
| LF-43 | Users, sessions, and auth token schema with fixtures | high | Database migration |
| LF-47 | Sign-in service, sessions, and auth routes | high | Authentication and sessions |
| LF-53 | Sign-in screen and app shell | low | UI only; no permission logic |
| LF-59 | Invite and reset tokens with auth routes | high | Authentication tokens and passwords |
| LF-65 | Forgot, reset, and set-password screens | low | UI only; no permission logic |
| LF-69 | Audit log schema, trigger, and record service | high | Database migration |
| LF-73 | Audit log route and screen | medium | HR-only data screen; permission check reused, not new |
| LF-79 | Working-day counting and notice dates | low | Pure domain rules |
| LF-83 | Date, notice, and booking-window rules | low | Pure domain rules |
| LF-88 | Overlap, reason, portion, and request-limit rules | low | Pure domain rules |
| LF-94 | Entitlement, availability, and carry-forward formulas | low | Pure domain rules |
| LF-100 | Holiday schema, service, and routes | high | Database migration |
| LF-105 | Holiday admin screen | low | UI only; no permission logic |
| LF-109 | Balance schema, provisioning helper, and fixtures | high | Database migration |
| LF-113 | Balances service and /me/balances | medium | Transactions or concurrency; no auth or migration |
| LF-116 | Dashboard balance cards and upcoming leave | low | UI only; no permission logic |
| LF-120 | Leave request schema and repositories | high | Database migration |
| LF-124 | Initial routing rule | low | Pure domain rules |
| LF-127 | Submit service with balance lock and request routes | medium | Transactions or concurrency; no auth or migration |
| LF-134 | Preview route and new-request screen | low | UI only; no permission logic |
| LF-139 | Request state transitions | low | Pure domain rules |
| LF-144 | Approve and reject service and routes | high | Permissions: who may decide a request |
| LF-150 | Approvals queue and request detail screens | low | UI only; no permission logic |
| LF-155 | Cancellation rules, service, and route | high | Permissions: HR cancels other users' requests |
| LF-160 | My requests list with cancel action | low | UI only; no permission logic |
| LF-164 | Team calendar and absence warning services | high | Permissions: leave-type visibility |
| LF-169 | Team calendar screen and warning banner | low | UI only; no permission logic |
| LF-174 | Job runs table and scheduler registration | high | Database migration |
| LF-177 | Pending sweep reminders and escalation | medium | Scheduled or background work; repeat safety |
| LF-182 | Provision-next-year, year-rollover, and purge-sessions jobs | medium | Scheduled or background work; repeat safety |
| LF-188 | User create and update with reporting-line rules | high | Permissions: roles, reporting lines, HR coverage |
| LF-193 | Users admin screen | low | UI only; no permission logic |
| LF-197 | Balance adjustment service, route, and dialog | high | Permissions: HR may not adjust own balance |
| LF-202 | Deactivate user service and route | high | Security: ends sessions and access |
| LF-207 | Deactivate action in the users screen | low | UI only; no permission logic |
| LF-210 | CSV leave report service, route, and screen | medium | CSV formula protection and streaming; reuses existing HR route checks |
| LF-217 | Server-side permission review across all routes | high | Permissions across every route |
| LF-222 | Notification events and recipients | medium | Recipient rules for every event; no auth or migration |
| LF-226 | Loading, empty, and error states on every screen | low | UI only; no permission logic |
| LF-229 | Accessibility and 360 px layout fixes | low | UI only; no permission logic |

## Regenerating

The file came from a generator script in a session scratchpad, which does not persist. Regenerating should start from this record and the pack, and the result must again pass the plan checks.
