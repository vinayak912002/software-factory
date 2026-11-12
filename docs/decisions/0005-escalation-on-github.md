# 0005 · Escalations stay on GitHub issues only

- Date: 2026-11-12
- Status: Accepted (owner)
- Brief sections: 7.10, 7.14

## Decision

- Escalations (`factory-escalation`), high-risk plan approvals (`factory-plan-approval`), and the production go or no-go (`factory-release`) are GitHub issues only. Jira is not used for escalation.
- Jira shows the affected task as `Blocked`, with a comment linking the GitHub issue.
- Plan approvals are answered only by the escalation owner with `pass`, `revise: <feedback>`, or `block: <reason>`.

## Why

The owner chose GitHub. It also matches the pack's `15-autonomy-policy.md`, which requires a GitHub issue labeled `factory-escalation`, so no change to the approved input pack is needed.
