# 0055 · Answer polling, reminders, and the plan-approval gate

- Date: 2026-11-16
- Status: Accepted. The items marked **(flag if wrong)** are my choices, made because the brief does not settle them.
- Task: E2-S4-T3
- Brief sections: 7.10, 7.13, 7.15
- Builds on: decisions 0005 (GitHub only; plan-approval answers), 0013 (reminders every `reminder_hours`), 0050 (dry-run file shape), 0053 (live issues; the local file is the reference in both modes), 0054 (the escalation flow)

## PyGithub API confirmed (installed `pygithub` 2.10.0, read in `.venv/Lib/site-packages/github/`)

- `Repository.get_issue(number)` returns a lazy `Issue` built from its URL. Reading an attribute such as `state` makes it `GET /repos/{o}/{r}/issues/{n}`.
- `Issue.state` is `"open"` or `"closed"`. `Issue.closed_at` is a timezone-aware `datetime`, or `None` while the issue is open. GitHub timestamps are parsed by `_datetime_from_github_isoformat`.
- `Issue.get_comments()` is a `PaginatedList[IssueComment]` over `GET .../issues/{n}/comments`. `IssueComment` has `.id`, `.user.login`, `.body`, and `.created_at`.
- `Issue.create_comment(body)` posts `POST .../issues/{n}/comments`. That is a POST, so `github_retry()` never repeats it (decision 0053 item 7).

## Design (`factory.escalation.poll`)

1. **One reader for both modes.** The issue is read through its local file, which is `escalations.issue_ref` or the plan-approval path.
   - A file with a `github` key is a live issue. Its state, `closed_at`, and comments come from GitHub.
   - Any other file is a dry-run issue. Its comments are the file's `comments` entries that have an `author` and a `body`, followed by the `answer` field. Its state is the file's `state`.
2. **Dry-run answer shape (flag if wrong).** The owner writes `"answer": {"author": "<login>", "body": "<comment>"}` and sets `"state": "closed"`. The same rules then apply as in live mode, so a non-owner or a wrong form is ignored in dry-run mode too. A malformed `answer`, such as a bare string, is reported as ignored, so the owner learns the shape is wrong.
3. **One rule for every kind.** Brief §7.10 says plan approvals and the go or no-go "work the same way".
   - The comment must be from the answerer: `escalation.owner`, or `escalation.release_approver` for a release. GitHub logins are compared ignoring case, as GitHub does.
   - Its body must be in the kind's form (`parse_answer`). Surrounding whitespace is stripped. The keywords and the `Answer:` prefix must match exactly, as the brief writes them. The text after a prefix may not be blank.
     - Escalation: `Answer: <text>`.
     - Plan approval: `pass`, `revise: <feedback>`, or `block: <reason>`, with no `Answer:` prefix.
     - Release: `go` or `no-go: <reason>`.
   - **The issue must be closed after the answer.** For plan approvals and releases, the owner confirmed this on 2026-11-16: "do what it says", meaning brief §7.10's "works the same way" (decision 0056). In live mode, a comment newer than `closed_at` is ignored. A valid answer on an open issue is returned as `pending`, not as the answer. A closed issue with no valid answer is not answered.
   - The latest valid comment wins.
   - The plan-approval and release issue bodies now say "then close this issue. Other comments are ignored." The escalation body already said so.
4. **Ignored comments are logged.** Each one gets an `answer_ignored` event naming the comment, its author, and the reason. Events are reported once per poller: a `seen` set lives in `poll_for_answer` and in each `PlanApprovalGate`.
5. **Reminders (decision 0013).**
   - They are posted for escalations and plan approvals only. Decision 0013 names only those two, so a release issue gets none.
   - A reminder is due when `now - last >= reminder_hours`. `last` is the newest reminder's time, or the file's `created_at` if there is none.
   - Live mode posts a GitHub comment. Its time is GitHub's `created_at`. Dry-run mode appends `{id: reminder-<n>, author: "factory", body, created_at, reminder: true}` to the file's `comments`, through a temp file and rename.
   - Every reminder body starts with `<!-- factory-reminder -->`. Such a comment is never an answer, even when the token belongs to the owner's own account.
   - The last reminder is read from the issue itself, so nothing else is stored and a restart keeps the schedule.
   - Reminders stop once the issue has an answer.
   - Reminders do not go to the Slack webhook. Decision 0013 names only the comment or the file entry.
6. **`check_issue` and `poll_for_answer`.** `check_issue(path, config, now=, repo=, on_event=, seen=, remind=)` looks once and posts a reminder when one is due. `poll_for_answer(path, config, ...)` looks, then sleeps `escalation.poll_seconds`, until there is an answer. It returns an `Answer(kind, issue_id, issue_path, author, comment_id, verdict, text)`. `max_polls` bounds it for tests and raises `AnswerNotReceivedError` when it runs out.
7. **Failures.** A GitHub or network error while reading comments or posting a reminder raises `GithubUnavailableError` (`STUCK-PERMISSION`). The message names the repository and the HTTP status, never the token. GETs are already retried by `github_retry()`. A missing or malformed issue file raises `IssueFileError`.
8. **The plan-approval gate.** `PlanApprovalGate(config, session_factory, run_id, task_ids, repo=, on_event=, now=, notify=)` fills the `await_plan_approval` node's two seams.
   - `RpiContext.request_plan_approval = gate.request`. The node calls it on every run with a `PlanApprovalRequest(run_id, story_key, task_key, plan_round, plan, verdict)`, built from the state's plan and critique records.
     - It opens the round's issue (`create_plan_approval_issue`, idempotent).
     - **(flag if wrong)** It notifies the owner once, with the same webhook, failure handling, and events as decision 0054. The marker is `runs/<run>/github/notifications/<task>.plan-<round>.json`. §7.10 step 3 sends a notification, and plan approvals "work the same way".
   - `RpiContext.plan_approval = gate`. The gate looks at the round's issue once and posts a reminder if one is due. It returns `None` while the issue has no answer, so the task stays `awaiting_approval`. With an answer it returns `OwnerApproval(verdict, text)`. The node already routes `pass` to implement, `revise` back to plan with the feedback as an `owner` finding, and `block` to `stopped`.
   - Each answer writes one `plan_reviews` row with reviewer `owner`, the plan round, and the verdict. `revise` stores the finding `{cites: "owner", text}`. `block` stores the reason. `stop_code` is null. The row is keyed by task, round, and reviewer, so a rerun adds none. `record_verdict` gained a `reviewer=` keyword for this; it defaults to `critic`.

## Not in this task

- Recording an escalation answer in `decisions` and `docs/decisions/`, resetting attempts, and resuming the story: E2-S5-T1. It calls `poll_for_answer` on `escalations.issue_ref`.
- Which loop polls an `awaiting_approval` task, and reruns its chain once the gate has an answer, is the scheduler's job (E3). Until then the node looks once each time it runs.
- No `escalations` row (kind `plan_approval`) is written for plan approvals. The issue file and the `plan_reviews` row are the record.
- A race between the owner editing a dry-run file and a reminder being appended: one orchestrator writes these files, and the owner edits them rarely.
