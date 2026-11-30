"""Answers on escalation, plan-approval, and release issues (brief §7.10; decision 0055).

An issue is read through its local file (``escalations.issue_ref``, decisions 0050, 0053):

- a file with a ``github`` key is a live issue: its state, ``closed_at``, and comments
  come from GitHub through PyGithub;
- any other file is a dry-run issue: its ``comments`` list, then its ``answer`` object
  (``{"author": ..., "body": ...}``, written by the owner), and its ``state``.

One rule for every kind, as §7.10 says each "works the same way":

1. the comment is from the person who answers the kind: ``escalation.owner``, or
   ``escalation.release_approver`` for a release (GitHub logins, compared ignoring case);
2. its body is in the kind's form (:func:`parse_answer`):
   - escalation: ``Answer: <text>``;
   - plan approval: ``pass``, ``revise: <feedback>``, or ``block: <reason>``;
   - release: ``go`` or ``no-go: <reason>``;
3. the issue is closed after it (live: the comment is not newer than ``closed_at``).

The latest comment that passes 1 and 2 is the answer once the issue is closed. Other
comments are ignored and reported (``answer_ignored`` events, once per comment per
poller). The factory's reminders carry :data:`REMINDER_MARKER` and are never answers.

Reminders (decision 0013): while an escalation or plan-approval issue has no answer, a
reminder is posted every ``reminder_hours`` after the issue's ``created_at`` or the last
reminder: a GitHub comment in live mode, an entry appended to ``comments`` in dry-run
mode. The last reminder is read from the issue itself, so nothing else is stored.

:func:`check_issue` looks once; :func:`poll_for_answer` looks every ``poll_seconds`` until
an answer arrives. :class:`PlanApprovalGate` is the ``await_plan_approval`` node's two
seams: it opens (and notifies) the plan-approval issue and turns the owner's answer into
an :class:`~factory.rpi.nodes.OwnerApproval` and a ``plan_reviews`` row.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from github import GithubException
from github.Issue import Issue
from github.Repository import Repository
from sqlalchemy.orm import Session, sessionmaker

from factory.config import FactoryConfig
from factory.db.models import Reviewer
from factory.escalation.diagnosis import EventSink
from factory.escalation.github_issues import (
    GithubUnavailableError,
    IssueKind,
    PlanApprovalSpec,
    create_plan_approval_issue,
    github_dir,
    open_repo,
    plan_approval_issue_path,
)
from factory.escalation.notify import issue_message, notify_owner
from factory.rpi.nodes import OwnerApproval, PlanApprovalRequest, VerdictRecord
from factory.rpi.reviews import record_verdict

#: The prefix of an escalation answer (§7.10 step 4).
ANSWER_PREFIX = "Answer:"
#: The prefix of an answer that reopens the story's locked tests (decision 0105).
REOPEN_TESTS_PREFIX = "reopen-tests:"
#: First line of every reminder the factory posts; such a comment is never an answer.
REMINDER_MARKER = "<!-- factory-reminder -->"
#: ``author`` of a reminder entry in a dry-run file.
FACTORY_AUTHOR = "factory"
#: Reminders are posted on these kinds only (decision 0013).
REMINDED_KINDS: frozenset[str] = frozenset({"escalation", "plan_approval"})

ANSWER_EVENT = "answer_received"
IGNORED_EVENT = "answer_ignored"
REMINDER_EVENT = "answer_reminder"
PLAN_APPROVAL_ISSUE_EVENT = "plan_approval_issue"
PLAN_APPROVAL_NOTIFIED_EVENT = "plan_approval_notified"
NOTIFICATION_FAILED_EVENT = "notification_failed"
NOTIFICATION_SKIPPED_EVENT = "notification_skipped"

#: The answer forms, as the issue bodies and reminders state them.
FORMS: Mapping[str, str] = {
    "escalation": "`Answer: <your answer>` or `reopen-tests: <what to fix>`",
    "plan_approval": "exactly one of `pass`, `revise: <feedback>`, or `block: <reason>`",
    "release": "`go` or `no-go: <reason>`",
}

AnswerVerdict = Literal["pass", "revise", "block", "go", "no-go", "reopen-tests"]


class AnswerNotReceivedError(Exception):
    """:func:`poll_for_answer` stopped after ``max_polls`` without an answer."""


class IssueFileError(ValueError):
    """The issue's local file is missing or not in the shape decision 0050 sets."""


@dataclass(frozen=True)
class Comment:
    """One comment as the rules read it. ``created_at`` is ``None`` in a dry-run answer."""

    id: str
    author: str
    body: str
    created_at: datetime | None = None

    @property
    def is_reminder(self) -> bool:
        return self.body.lstrip().startswith(REMINDER_MARKER)


@dataclass(frozen=True)
class IssueView:
    """An issue's state and comments, from GitHub or from its dry-run file."""

    path: Path
    kind: IssueKind
    issue_id: str
    created_at: datetime
    closed: bool
    closed_at: datetime | None
    comments: tuple[Comment, ...]
    live: bool


@dataclass(frozen=True)
class ParsedAnswer:
    verdict: AnswerVerdict | None
    """``None`` for an escalation answer, which is free text; ``reopen-tests`` for an
    escalation answer that reopens the story's locked tests (decision 0105)."""
    text: str


@dataclass(frozen=True)
class Answer:
    """A valid answer: who gave it, in which comment, and what it says."""

    kind: IssueKind
    issue_id: str
    issue_path: Path
    author: str
    comment_id: str
    verdict: AnswerVerdict | None
    text: str

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "issue_id": self.issue_id,
            "issue_path": str(self.issue_path),
            "author": self.author,
            "comment_id": self.comment_id,
            "verdict": self.verdict,
            "text": self.text,
        }


@dataclass(frozen=True)
class Ignored:
    """A comment that is not an answer, and why."""

    comment_id: str
    author: str
    reason: str


@dataclass(frozen=True)
class PollResult:
    """What one look at an issue found.

    ``answer`` is set only when the issue is closed after a valid answer. ``pending`` is a
    valid answer on an issue that is still open. ``reminded`` is true when this look
    posted a reminder.
    """

    answer: Answer | None
    pending: Answer | None
    ignored: tuple[Ignored, ...]
    reminded: bool


# --- the rules --------------------------------------------------------------------------


def parse_answer(kind: IssueKind, body: str) -> ParsedAnswer | None:
    """The answer in ``body`` for ``kind``, or ``None`` when it is not in the kind's form.

    Keywords and the ``Answer:`` prefix are matched exactly, as §7.10 writes them. The
    text after a prefix may not be blank.
    """
    text = body.strip()
    if kind == "escalation":
        return _after(text, ANSWER_PREFIX, None) or _after(
            text, REOPEN_TESTS_PREFIX, "reopen-tests"
        )
    if kind == "plan_approval":
        if text == "pass":
            return ParsedAnswer("pass", "")
        return _after(text, "revise:", "revise") or _after(text, "block:", "block")
    if text == "go":
        return ParsedAnswer("go", "")
    return _after(text, "no-go:", "no-go")


def _after(text: str, prefix: str, verdict: AnswerVerdict | None) -> ParsedAnswer | None:
    if not text.startswith(prefix):
        return None
    rest = text[len(prefix) :].strip()
    return ParsedAnswer(verdict, rest) if rest else None


def answerer(kind: IssueKind, config: FactoryConfig) -> str:
    """Who may answer ``kind``: the release approver for a release, else the owner."""
    if kind == "release":
        return config.escalation.release_approver
    return config.escalation.owner


def find_answer(view: IssueView, config: FactoryConfig) -> tuple[Answer | None, list[Ignored]]:
    """The latest valid answer on ``view`` (closed or not) and the comments ignored."""
    who = answerer(view.kind, config)
    found: Answer | None = None
    ignored: list[Ignored] = []
    for comment in view.comments:
        if comment.is_reminder:
            continue
        if comment.author.casefold() != who.casefold():
            ignored.append(Ignored(comment.id, comment.author, f"not from {who}"))
            continue
        parsed = parse_answer(view.kind, comment.body)
        if parsed is None:
            reason = f"not in the form {FORMS[view.kind]}"
            ignored.append(Ignored(comment.id, comment.author, reason))
            continue
        late = (
            view.closed_at is not None
            and comment.created_at is not None
            and comment.created_at > view.closed_at
        )
        if late:  # the issue must be closed after the answer
            ignored.append(Ignored(comment.id, comment.author, "written after the issue closed"))
            continue
        found = Answer(
            kind=view.kind,
            issue_id=view.issue_id,
            issue_path=view.path,
            author=comment.author,
            comment_id=comment.id,
            verdict=parsed.verdict,
            text=parsed.text,
        )
    return found, ignored


# --- reading the issue -------------------------------------------------------------------


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IssueFileError(f"cannot read the issue file {path}: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or data.get("kind") not in FORMS:
        raise IssueFileError(f"{path} is not an issue file")
    return data


def _time(value: object, what: str) -> datetime:
    if not isinstance(value, str):
        raise IssueFileError(f"{what} is not a timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise IssueFileError(f"{what} is not a timestamp: {value!r}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _file_comment(n: int, entry: object) -> Comment | None:
    """A dry-run ``comments`` entry; an entry without author and body is skipped."""
    if not isinstance(entry, dict):
        return None
    author, body = entry.get("author"), entry.get("body")
    if not isinstance(author, str) or not isinstance(body, str):
        return None
    created = entry.get("created_at")
    when = _time(created, f"comment {n} created_at") if created is not None else None
    return Comment(str(entry.get("id", f"comment-{n}")), author, body, when)


def _dry_run_view(path: Path, data: dict[str, Any]) -> IssueView:
    comments = [
        c for n, e in enumerate(data.get("comments") or [], 1) if (c := _file_comment(n, e))
    ]
    answer = data.get("answer")
    if answer is not None:  # a malformed answer is still listed, so it is reported ignored
        fields = answer if isinstance(answer, dict) else {}
        author, body = fields.get("author"), fields.get("body")
        comments.append(
            Comment(
                "answer",
                author if isinstance(author, str) else "",
                body if isinstance(body, str) else "",
            )
        )
    return IssueView(
        path=path,
        kind=data["kind"],
        issue_id=str(data["id"]),
        created_at=_time(data.get("created_at"), "created_at"),
        closed=data.get("state") == "closed",
        closed_at=None,
        comments=tuple(comments),
        live=False,
    )


def _live_issue(data: dict[str, Any], config: FactoryConfig, repo: Repository | None) -> Issue:
    github = data["github"]
    if not isinstance(github, dict) or not isinstance(github.get("number"), int):
        raise IssueFileError("the issue file's github key has no issue number")
    live = repo if repo is not None else open_repo(config)
    return live.get_issue(github["number"])


def _live_view(
    path: Path, data: dict[str, Any], config: FactoryConfig, repo: Repository | None
) -> tuple[IssueView, Issue]:
    issue = _live_issue(data, config, repo)
    try:
        closed = issue.state == "closed"
        closed_at = issue.closed_at if closed else None
        comments = tuple(
            Comment(str(c.id), c.user.login if c.user else "", c.body or "", c.created_at)
            for c in issue.get_comments()
        )
    except (GithubException, OSError) as exc:
        raise _unavailable(data, exc) from exc
    view = IssueView(
        path=path,
        kind=data["kind"],
        issue_id=str(data["id"]),
        created_at=_time(data.get("created_at"), "created_at"),
        closed=closed,
        closed_at=closed_at,
        comments=comments,
        live=True,
    )
    return view, issue


def _unavailable(data: Mapping[str, Any], exc: Exception) -> GithubUnavailableError:
    status = exc.status if isinstance(exc, GithubException) else None
    what = f"HTTP {status}" if status is not None else type(exc).__name__
    repo = data.get("github", {}).get("repo", "?")
    return GithubUnavailableError(f"GitHub comment call on {repo} failed: {what}")


def read_issue(path: Path, config: FactoryConfig, *, repo: Repository | None = None) -> IssueView:
    """The issue's state and comments; live when its file has a ``github`` key."""
    data = _load(path)
    if "github" in data:
        return _live_view(path, data, config, repo)[0]
    return _dry_run_view(path, data)


# --- reminders ----------------------------------------------------------------------------


def last_reminder(view: IssueView) -> datetime:
    """When the last reminder was posted, or the issue was created if none was."""
    times = [c.created_at for c in view.comments if c.is_reminder and c.created_at is not None]
    return max([view.created_at, *times])


def reminder_due(view: IssueView, config: FactoryConfig, now: datetime) -> bool:
    """True when an unanswered escalation or plan approval is owed a reminder."""
    if view.kind not in REMINDED_KINDS:
        return False
    every = timedelta(hours=config.escalation.reminder_hours)
    return now - last_reminder(view) >= every


def reminder_text(view: IssueView, config: FactoryConfig) -> str:
    who = answerer(view.kind, config)
    return (
        f"{REMINDER_MARKER}\nReminder: this issue still needs an answer from {who}."
        f" Comment {FORMS[view.kind]}, then close the issue."
    )


def _append_reminder(path: Path, text: str, now: datetime) -> None:
    """Append a reminder entry to a dry-run file (temp file + rename)."""
    data = _load(path)
    comments = list(data.get("comments") or [])
    number = sum(1 for c in comments if isinstance(c, dict) and c.get("reminder")) + 1
    comments.append(
        {
            "id": f"reminder-{number}",
            "author": FACTORY_AUTHOR,
            "body": text,
            "created_at": now.astimezone(UTC).isoformat(),
            "reminder": True,
        }
    )
    data["comments"] = comments
    temp = path.with_name(f".{path.name}.tmp")
    body = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(body, encoding="utf-8", newline="\n")
    temp.replace(path)


# --- one look, and the loop ---------------------------------------------------------------


def _no_event(_kind: str, _message: str, _data: dict[str, Any]) -> None:
    return None


def check_issue(
    path: Path,
    config: FactoryConfig,
    *,
    now: datetime | None = None,
    repo: Repository | None = None,
    on_event: EventSink | None = None,
    seen: set[str] | None = None,
    remind: bool = True,
) -> PollResult:
    """Look at the issue once; post a reminder if one is due and there is no answer.

    ``seen`` holds the IDs of comments already reported as ignored; each is reported (an
    ``answer_ignored`` event) only the first time. A GitHub failure raises
    :class:`GithubUnavailableError` (``STUCK-PERMISSION``).
    """
    emit = on_event or _no_event
    clock = now or datetime.now(UTC)
    data = _load(path)
    issue: Issue | None = None
    if "github" in data:
        view, issue = _live_view(path, data, config, repo)
    else:
        view = _dry_run_view(path, data)
    base = {"kind": view.kind, "issue_id": view.issue_id, "issue_ref": str(path)}
    found, ignored = find_answer(view, config)
    reported = seen if seen is not None else set()
    for item in ignored:
        if item.comment_id in reported:
            continue
        reported.add(item.comment_id)
        emit(
            IGNORED_EVENT,
            f"{view.issue_id}: comment {item.comment_id} by {item.author or '?'} ignored"
            f" ({item.reason})",
            {**base, "comment_id": item.comment_id, "author": item.author, "reason": item.reason},
        )
    if found is not None and view.closed:
        emit(
            ANSWER_EVENT,
            f"{view.issue_id}: answered by {found.author}",
            {**base, "comment_id": found.comment_id, "verdict": found.verdict},
        )
        return PollResult(found, None, tuple(ignored), False)
    reminded = False
    if remind and reminder_due(view, config, clock):
        text = reminder_text(view, config)
        if issue is not None:
            try:
                issue.create_comment(text)
            except (GithubException, OSError) as exc:
                raise _unavailable(data, exc) from exc
        else:
            _append_reminder(path, text, clock)
        reminded = True
        emit(REMINDER_EVENT, f"{view.issue_id}: reminder posted", base)
    return PollResult(None, found, tuple(ignored), reminded)


def poll_for_answer(
    path: Path,
    config: FactoryConfig,
    *,
    repo: Repository | None = None,
    on_event: EventSink | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    max_polls: int | None = None,
) -> Answer:
    """Look every ``escalation.poll_seconds`` until the issue has an answer; return it.

    Reminders are posted as they fall due. ``max_polls`` bounds the looks (tests); past
    it :class:`AnswerNotReceivedError` is raised.
    """
    seen: set[str] = set()
    polls = 0
    while True:
        result = check_issue(path, config, now=now(), repo=repo, on_event=on_event, seen=seen)
        polls += 1
        if result.answer is not None:
            return result.answer
        if max_polls is not None and polls >= max_polls:
            raise AnswerNotReceivedError(f"no answer on {path} after {polls} looks")
        sleep(config.escalation.poll_seconds)


# --- plan approvals (§7.15 step 5) ----------------------------------------------------------


def plan_notification_path(config: FactoryConfig, run_id: str, approval_id: str) -> Path:
    """The marker a sent plan-approval notification leaves, so a rerun sends none."""
    name = plan_approval_issue_path(config, run_id, approval_id).name
    return github_dir(config, run_id) / "notifications" / name


def notify_once(
    config: FactoryConfig,
    marker: Path,
    issue_id: str,
    path: Path,
    base: dict[str, Any],
    *,
    notify: Callable[[FactoryConfig, str], bool],
    now: Callable[[], datetime],
    emit: EventSink,
    notified_event: str,
    id_key: str = "issue_id",
) -> bool:
    """Send the issue's notification unless ``marker`` shows it was sent; ``True`` if sent.

    A failure or a missing webhook is an event, and the next call tries again. A sent
    notification leaves ``marker`` (``{<id_key>, issue_ref, sent_at, message}``).
    """
    if marker.is_file():
        return True
    message = issue_message(path)
    try:
        sent = notify(config, message)
    except Exception as error:  # the issue stands; the next look tries again
        emit(
            NOTIFICATION_FAILED_EVENT,
            f"{issue_id}: the owner was not notified ({error})",
            {**base, "error": type(error).__name__},
        )
        return False
    if not sent:
        emit(NOTIFICATION_SKIPPED_EVENT, f"{issue_id}: no webhook set", base)
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    temp = marker.with_name(f".{marker.name}.tmp")
    record = {
        id_key: issue_id,
        "issue_ref": str(path),
        "sent_at": now().astimezone(UTC).isoformat(),
        "message": message,
    }
    temp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(marker)
    emit(notified_event, f"{issue_id}: owner notified", base)
    return True


@dataclass
class PlanApprovalGate:
    """The ``await_plan_approval`` node's seams for one run.

    ``request`` (``RpiContext.request_plan_approval``) opens the round's
    ``factory-plan-approval`` issue and notifies the owner once. Calling the gate
    (``RpiContext.plan_approval``) looks at the issue once: ``None`` while it has no
    answer (posting a reminder when due), else the owner's
    :class:`~factory.rpi.nodes.OwnerApproval`, written to ``plan_reviews`` with reviewer
    ``owner``. ``task_ids`` maps Jira keys to ``tasks.id``.
    """

    config: FactoryConfig
    session_factory: sessionmaker[Session]
    run_id: str
    task_ids: Mapping[str, uuid.UUID]
    repo: Repository | None = None
    on_event: EventSink | None = None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    notify: Callable[[FactoryConfig, str], bool] = notify_owner
    seen: set[str] = field(default_factory=set)

    def emit(self, kind: str, message: str, data: dict[str, Any]) -> None:
        (self.on_event or _no_event)(kind, message, data)

    def request(self, request: PlanApprovalRequest) -> Path:
        spec = PlanApprovalSpec.from_plan(
            run_id=request.run_id,
            story_id=request.story_key,
            task_id=request.task_key,
            plan_round=request.plan_round,
            plan=request.plan,
            verdict=request.verdict,
        )
        existed = plan_approval_issue_path(self.config, spec.run_id, spec.approval_id).exists()
        path = create_plan_approval_issue(spec, self.config, now=self.now(), repo=self.repo)
        base = {"kind": "plan_approval", "issue_id": spec.approval_id, "issue_ref": str(path)}
        if not existed:
            self.emit(PLAN_APPROVAL_ISSUE_EVENT, f"{spec.approval_id}: approval issue", base)
        self.notify_once(spec.run_id, spec.approval_id, path, base)
        return path

    def notify_once(self, run_id: str, approval_id: str, path: Path, base: dict[str, Any]) -> bool:
        return notify_once(
            self.config,
            plan_notification_path(self.config, run_id, approval_id),
            approval_id,
            path,
            base,
            notify=self.notify,
            now=self.now,
            emit=self.emit,
            notified_event=PLAN_APPROVAL_NOTIFIED_EVENT,
            id_key="approval_id",
        )

    def task_id(self, task_key: str) -> uuid.UUID:
        """``tasks.id`` of ``task_key``: from ``task_ids``, else the run's task row.

        A rebuild round's fix task (decision 0137) gets its row after the gate was made.
        """
        if task_key in self.task_ids:
            return self.task_ids[task_key]
        from sqlalchemy import select

        from factory.db.models import Story as StoryRow
        from factory.db.models import Task as TaskRow

        with self.session_factory() as session:
            found = session.scalar(
                select(TaskRow.id)
                .join(StoryRow, TaskRow.story_id == StoryRow.id)
                .where(StoryRow.run_id == uuid.UUID(self.run_id), TaskRow.jira_key == task_key)
            )
        if found is None:
            raise KeyError(f"run {self.run_id} has no task {task_key}")
        return found

    def __call__(self, task_key: str, plan_round: int) -> OwnerApproval | None:
        approval_id = f"{task_key}.plan-{plan_round}"
        path = plan_approval_issue_path(self.config, self.run_id, approval_id)
        if not path.is_file():
            return None
        result = check_issue(
            path,
            self.config,
            now=self.now(),
            repo=self.repo,
            on_event=self.on_event,
            seen=self.seen,
        )
        answer = result.answer
        if answer is None:
            return None
        verdict = answer.verdict
        if verdict not in ("pass", "revise", "block"):  # parse_answer allows no other
            raise IssueFileError(f"{path}: {verdict!r} is not a plan approval")
        findings: list[dict[str, Any]] = (
            [{"cites": "owner", "text": answer.text}] if verdict == "revise" else []
        )
        record_verdict(
            self.session_factory,
            self.task_id(task_key),
            VerdictRecord(
                task_key=task_key,
                round=plan_round,
                verdict=verdict,
                findings=findings,
                reason=answer.text if verdict == "block" else None,
                stop_code=None,
            ),
            reviewer=Reviewer.OWNER,
        )
        return OwnerApproval(verdict, answer.text)


__all__ = [
    "ANSWER_EVENT",
    "ANSWER_PREFIX",
    "FACTORY_AUTHOR",
    "FORMS",
    "IGNORED_EVENT",
    "PLAN_APPROVAL_ISSUE_EVENT",
    "PLAN_APPROVAL_NOTIFIED_EVENT",
    "REMINDED_KINDS",
    "REMINDER_EVENT",
    "REMINDER_MARKER",
    "REOPEN_TESTS_PREFIX",
    "Answer",
    "AnswerNotReceivedError",
    "Comment",
    "Ignored",
    "IssueFileError",
    "IssueView",
    "ParsedAnswer",
    "PlanApprovalGate",
    "PollResult",
    "answerer",
    "check_issue",
    "find_answer",
    "last_reminder",
    "notify_once",
    "parse_answer",
    "plan_notification_path",
    "poll_for_answer",
    "read_issue",
    "reminder_due",
    "reminder_text",
]
