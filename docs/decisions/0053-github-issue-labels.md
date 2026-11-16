# 0053 · Live GitHub issues, labels, and notifications

- Date: 2026-11-16
- Status: Accepted. The choices marked **(flag if wrong)** were made inside the task.
- Brief sections: 7.10, 9
- Task: E2-S4-T2
- Builds on: decisions 0050 (dry-run issue files), 0051 (the escalation flow sends the notification)

## PyGithub API confirmed (installed `pygithub` 2.10.0, read in `.venv/Lib/site-packages/github/`)

- `Github(auth=Auth.Token(token), base_url=, timeout=, retry=, lazy=, seconds_between_requests=, seconds_between_writes=)`. `Auth.Token` sends `Authorization: token <token>`. The defaults pause 0.25 s between requests and 1 s between writes.
- `Github(lazy=True).get_repo("owner/repo")` makes no request; `full_name` comes from the URL.
- `Repository.create_issue(title, body=, labels=[str], assignees=[str])` posts `/repos/{o}/{r}/issues`.
- `Repository.get_issues(state="open", labels=[str])` lists `/repos/{o}/{r}/issues?state=open&labels=a,b`. The list includes pull requests.
- `Repository.get_labels()` and `Repository.create_label(name, color, description)`.
- An `Issue` from a list is not "completed". Reading an attribute the list left out, such as `pull_request` on a plain issue, makes PyGithub fetch the issue again. A pull request's `html_url` has `/pull/`, so the factory reads that instead.
- `GithubRetry(**urllib3 Retry kwargs)` retries 403 rate limits and 5xx. By default it also retries POST.
- Errors are `GithubException` (with `.status`); network failures are `requests` errors, which are `OSError`s.

## Design

1. **Which repository.** Live issues go to the app repository, `app_repo`, given as `owner/repo` or a `github.com` URL (`https://…`, `git@github.com:…`, with or without `.git`). A local path or another host is refused with `GithubUnavailableError`. **(flag if wrong)**
2. **The token.** `GITHUB_TOKEN` is the fine-grained token of brief §9. It needs Issues read and write on the app repository, plus Metadata read. `load_config` already requires it when `github.dry_run: false`.
3. **Labels.** There are three labels, each with a colour and a description in `LABELS`: `factory-escalation`, `factory-plan-approval`, and `factory-release`. Before creating an issue, the factory checks the repository's labels and creates a missing one. The colours are cosmetic. **(flag if wrong)**
4. **Assignees.** Escalations and plan approvals are assigned to `escalation.owner`. Releases are assigned to `escalation.release_approver`. This is the same as dry-run mode.
5. **Idempotency, in order:**
   1. The local file `runs/<run>/github/<folder>/<id>.json` exists: return it without calling GitHub.
   2. An open issue (not a pull request) has the label and exactly the same title: record it and create nothing. The titles are unique per issue (decision 0050 item 6), and this step covers a crash between creating the issue and writing the file.
   3. Otherwise, create the label if missing, then create the issue.
6. **One reference in both modes.** Live mode also writes the local file, in the dry-run shape plus `github: {repo, number, url}`. The `create_*` functions return its path in both modes, so `escalations.issue_ref` is always a path. E2-S4-T3 reads the issue number from the file in live mode, and reads `answer` from it in dry-run mode. **(flag if wrong)**
7. **Retries.** `github_retry()` = `GithubRetry(total=3, backoff_factor=1, max_rate_limit_wait=60, allowed_methods=urllib3 defaults)`. Those defaults do not include POST, so a retry can never open a second issue. GETs are retried after 5xx and rate limits.
8. **Failures.** A `GithubException` or `OSError` becomes `GithubUnavailableError`, a subclass of `InfrastructureUnavailableError`. `from_error` turns it into `STUCK-PERMISSION` (the brief §7.10 row for an unavailable service). The message names the repository and the HTTP status, never the token. Nothing is written on failure, so a rerun tries again.
9. **Notification** (`factory.escalation.notify`):
   - `send_notification(webhook_url, message)` posts `{"text": message}` as JSON. That is the shape Slack incoming webhooks accept. The owner confirmed Slack on 2026-11-16 ("let it be slack"), so `NOTIFY_WEBHOOK_URL` is a Slack incoming webhook.
   - It uses the standard library (`urllib.request`), so no dependency is added. Timeout 10 s, no retry, only `http(s)` URLs. Any 2xx is success. Anything else raises `NotificationError`. The webhook URL holds the hook's secret, so error messages leave it out and do not chain the original exception.
   - `notify_owner(config, message)` sends to `NOTIFY_WEBHOOK_URL`. It returns `False` and sends nothing when that is unset, because the variable is optional.
   - `issue_message(issue_path)` builds the text from the local file: `[<label>] <title>`, then `Answer needed from <assignee>: <GitHub URL>` (or `dry-run file <path>`).
10. **Who sends.** The `create_*` functions do not send the notification. Decision 0051 orders the escalation flow (E2-S4-T4) as: issue, then `issue_ref`, then notification. That flow also sends in dry-run mode, and it must tolerate a failed notification. Sending from inside `create_*` would break that order and could not be tolerated separately.

## Tests

`tests/unit/test_github_live.py` drives the real PyGithub client over HTTP against `tests/unit/fake_github.py`, a local stand-in for the issue and label endpoints, and against a fake webhook. Test configs pass `throttle=False` to `open_repo`, which drops PyGithub's pauses.

## Changed outside the task's file list

- `tests/unit/test_github_dry_run.py`: the test that live mode raises `NotImplementedError` now checks that live mode with the template's placeholder `app_repo` is refused.
- `.env.example`: comments on the token's permissions and the webhook payload.
