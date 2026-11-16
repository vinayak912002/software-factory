# 0050 · Dry-run GitHub issues: file layout, IDs, and what each issue holds

- Date: 2026-11-16
- Status: Accepted. No library API is used; the choices marked **(flag if wrong)** were made inside the task.
- Brief sections: 7.10, 7.13, 7.15
- Task: E2-S4-T1
- Builds on: decisions 0044 (stop codes, `EscalationRequest`), 0049 (diagnosis text)

## Design

1. **One file per issue, named by a stable ID.** In `github.dry_run: true` mode:
   - Escalations go to `runs/<run-id>/github/issues/<escalation-id>.json`. The ID is the `escalations` row's UUID, which is the same on every rerun (decision 0044).
   - Plan approvals go to `github/plan-approvals/<task>.plan-<round>.json`, matching `PlanApprovalLookup(task_key, plan_round)`.
   - Releases go to `github/releases/<release-id>.json`. The caller (E4) picks the release ID, because a run may ask again after a no-go. **(flag if wrong)**
2. **Idempotent by existence.** If the file exists, it is returned as is and never rewritten, even when the new spec differs. That keeps an answer (or reminders) already written into the file by E2-S4-T3 or by the owner. The write is temp file + rename. There is no lock, because one orchestrator writes these files.
3. **File shape** (`format: 1`): `kind`, `id`, `title`, `body` (Markdown, as the live issue will show it), `labels`, `assignees`, `state: "open"`, `created_at` (UTC), `spec` (the spec's JSON), `comments: []`, `answer: null`. E2-S4-T3 watches `answer` and appends reminders to `comments`. **(flag if wrong)**
4. **`IssueSpec.from_escalation(request, diagnosis=, what_was_tried=, source_docs=, blocked_work=)`:**
   - The raw error is the request's `reason`. `details`, `step`, and `detector` are kept too.
   - For a question-caused stop (`question_id` set), the question is the agent's question, with its `options`. `source_docs` defaults to its cited `ids`.
   - Any other stop asks the fixed question `How should the factory continue with this task?` with no options. The factory does not invent options. **(flag if wrong)**
   - What was tried and the blocked work come from the caller. `EscalationRequest` does not carry them.
5. **The diagnosis must carry its label.** `IssueSpec.diagnosis` must start with `AI-written diagnosis:` (what `run_diagnosis` returns). A release `summary`, when given, must start with `AI-written` (§7.12).
6. **Titles are unique per issue**, for live mode's search for an open issue by title (E2-S4-T2):
   - `[<stop code>] <story>/<task>: escalation <id>`
   - `[plan approval] <story>/<task>: plan round <n>`
   - `[go or no-go] run <run>: release <id>`
7. **Assignees.** Escalations and plan approvals go to `escalation.owner`. Releases go to `escalation.release_approver`. The body names who may answer and how. It uses the name without `@`, so no one is notified twice; live mode assigns the person.
8. **Safety.** IDs used as file names may not hold `/`, `\`, `:`, NUL, or be `.`/`..`. Raw errors go in a code fence longer than any backtick run in the text, so error text cannot add fake sections to the body.
9. **Live mode** raises `NotImplementedError` and writes nothing. That is E2-S4-T2.

## Not done here

- Calling `create_escalation_issue` from the `escalate` node's `on_escalation` sink (write the row, run the diagnosis, write the issue, then store the path in `escalations.issue_ref`). No task in the plan names this wiring. See the progress log's open question.
