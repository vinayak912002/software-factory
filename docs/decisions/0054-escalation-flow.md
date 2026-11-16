# 0054 · The escalation flow: from a stop to its issue and notification

- Date: 2026-11-16
- Status: Accepted. The items marked "flag if wrong" are my choices, made because the brief does not settle them.
- Task: E2-S4-T4
- Brief sections: 7.10
- Builds on: decisions 0044 (the `escalate` node), 0049 (diagnosis), 0050 (dry-run issues), 0051 (this task), 0053 (live issues, notifications)

## Decision

`factory.escalation.flow.EscalationFlow(config, session_factory, context, plan, runner, record_sink=, on_cost=, on_event=)` is the `EscalationSink` for `RpiContext(on_escalation=...)`. For each `EscalationRequest` it runs these steps, in order:

1. `database_escalation_sink`: write the row. A question's row already exists, written by `import_questions`.
2. `run_diagnosis`.
3. `IssueSpec.from_escalation(..., what_was_tried=, blocked_work=)`.
4. `create_escalation_issue`.
5. `escalations.issue_ref` = `str(path)`.
6. `notify_owner(config, issue_message(path))`.

`run(request)` returns `EscalationOutcome(escalation_id, diagnosis, issue_path, notified)`. `__call__` returns `None`, so the flow fits `EscalationSink`. `diagnose`, `create_issue`, and `notify` are seams for tests. Live tests pass `create_issue` bound to a `repo` from `open_repo(...)`.

### What was tried (flag if wrong)

- There is one entry per failed test run (`attempt-<n>`, in number order). Its failed checks come from the task's `attempts` rows, sorted by name. When no row names them, they come from `rpi_dir/tests-attempt-<n>.json`. The log path comes from that file. Example: `attempt-2: implemented the plan; the test run failed 3 check(s): test @AC-001:unit, ... (log: ...)`.
- Passed runs and the baseline are left out.
- When no test run failed (a critic block, a question, a limit, a failed session), there is one entry per RPI session file instead, in chain order (research, plan, critique, implement) and then by number. Example: `plan session 2 (planner, moderate tier): ended done`.

### Blocked work (flag if wrong)

- The list holds bare Jira keys, so the owner can search for them in Jira.
- First come the tasks blocked by the stopped task, directly or through other blocked tasks, in plan order.
- Then come the stories: the stopped task's own story (it cannot finish) and the story of each blocked task, in plan order.
- A story missing from the plan is listed first.

### Failures

- **Diagnosis.** If `run_diagnosis` (or the seam) raises, the text is `unavailable_text(...)` with a `diagnosis_failed` event. The issue is still written. A failed session is already handled inside `run_diagnosis` (decision 0049).
- **Issue (flag if wrong).** If `create_escalation_issue` raises (live GitHub unavailable, `GithubUnavailableError` = `STUCK-PERMISSION`), the flow writes an `escalation_issue_failed` event and raises again. The `escalate` node then fails, and the task is not checkpointed as `escalated`. The rerun reuses the row and the diagnosis and tries the issue again. Without an issue there is nothing to answer, so going on silently would leave the task stuck with nobody told.
- **Notification.** If it raises (`NotificationError`), the flow writes a `notification_failed` event and does not retry. The issue and `issue_ref` stand. The next run of the flow tries the notification again. If `NOTIFY_WEBHOOK_URL` is unset, the flow writes a `notification_skipped` event.

### Repeat-safe

- The row is written once.
- The diagnosis outcome is reused (`rpi_dir/diagnosis-<id>.json`), so no second session runs.
- The issue file is kept, and in live mode the GitHub issue is found again by its file or its title.
- `issue_ref` is written only if it changed.
- A sent notification leaves a marker at `runs/<run-id>/github/notifications/<escalation-id>.json` (sent time, issue ref, message). A rerun that finds the marker sends nothing. Only a successful send writes the marker.
- One case can send twice: a crash between the webhook's 2xx answer and the marker write. Avoiding it would need a two-phase send, and the webhook offers none.

## Not in this task

- Marking the story escalated and giving its slot to the next story (§7.10 step 1) belong to the scheduler (E3).
- Showing the task as blocked in Jira, with a link to the issue, is not in this task either.
- No stage node wires the flow yet. The test wires it into the real RPI chain on the smoke pack.
