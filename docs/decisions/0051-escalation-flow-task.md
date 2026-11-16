# 0051 · A task that connects a stop to its diagnosis, issue, and notification

- Date: 2026-11-16
- Status: Accepted. The owner chose this after E2-S4-T1 ("let us go with 3").
- Brief sections: 7.10
- Builds on: decisions 0044 (stop codes, the `escalate` node), 0049 (diagnosis), 0050 (dry-run issues)

## Problem

Brief §7.10 says that after a stop the factory records it, runs a diagnosis, opens an issue, and notifies the owner. The pieces exist separately:

- `database_escalation_sink` writes the `escalations` row.
- `run_diagnosis` writes the explanation (E2-S3-T1).
- `create_escalation_issue` writes the issue (E2-S4-T1).

The `escalate` node calls only the first. No task in the plan connected the others. A real run would therefore record a stop but never diagnose it, open its issue, or notify anyone. Nothing filled the issue's `what_was_tried` and `blocked_work` either.

## Options considered

1. Add the wiring to E2-S4-T2 (live GitHub and notification).
2. Add it to E2-S5-T1 (resume after an answer).
3. Add a new small task after E2-S4-T2.

## Decision

Option 3: new task **E2-S4-T4**, "Connect a stop to its diagnosis, issue, and notification".

- It runs after E2-S4-T2, because it needs `send_notification`. It runs before E2-S4-T3, so answer polling works on issues that real runs create.
- E2-S4-T3 now depends on E2-S4-T4.
- E2-S6-T1 (the fault tests, which check issue content) now depends on E2-S4-T4 instead of E2-S4-T1.
- The ID is T4 although the task runs third in its story. Renumbering T3 would break references to it elsewhere in the plan and the log.
- Work order for E2-S4: T2, then T4, then T3.
