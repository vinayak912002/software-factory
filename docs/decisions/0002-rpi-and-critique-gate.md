# 0002 · Research, plan, critique, implement (RPI) per Jira task

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 3, 7.5, 7.6, 7.10, 7.15

## Decision

Each Jira task runs: baseline test run → research → plan → **critique gate** → implement → test run. Each agent step is a fresh session; code decides every transition.

**Testing is separate.** Tests are written per story beforehand, as the pack's test plan (`12-test-plan.md`) describes, then reviewed and locked (stage 4, unchanged). The test runner is code, not an agent. Its log is given to the RPI steps. The implementation agent never runs the test suite.

**Critique gate** (owner's design):

- An independent critic checks the plan before any code is written and records `pass`, `revise`, or `block`.
- Nothing grades its own work: the critic runs in a fresh context on a different model from the planner (Opus vs Sonnet; decision 0004).
- `pass` proceeds; `revise` sends specific findings back to planning; `block` means a decision only a person can make, and must name an existing pack stop code (MISSING-INFO, CONFLICT, POLICY, SAFETY).
- Bounded: after `attempts_per_check` (3) revise verdicts the orchestrator escalates with `STUCK-RETRY-LIMIT`.
- A structurally invalid plan counts as `revise` without calling the critic, to save cost.

**Risk tiers.** Each Jira task carries `risk: low | medium | high`. Code raises a task to high if the plan touches a path in `critique.high_risk_paths`. A high-risk plan that passes the critic also needs the escalation owner's `pass` on a `factory-plan-approval` GitHub issue — shifting human review to short plans instead of large diffs.

**Retry ladder after a failed test run:**

1. First failure: implement again with the log and the same approved plan.
2. Same fingerprint again: back to plan + critique with the log; implement on the moderate tier.
3. Third match: escalate to a person with `STUCK-RETRY-LIMIT` on a GitHub issue.

The code reviewer and fix rounds after implementation are kept (§7.6).

## Why

Reading a short plan is far faster than reading a large diff, so the gate catches mistakes before they cost an implementation and test cycle, and keeps human attention for high-risk plans only. Separating "fixable" from "needs a person" keeps escalations rare and meaningful.
