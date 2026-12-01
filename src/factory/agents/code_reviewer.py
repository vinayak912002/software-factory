"""The code reviewer: one fresh session reviews a story's pull request (brief §7.6; decision 0068).

A story's pull request is its branch: every commit from where it left
``app_default_branch`` (``merge_base``) to ``HEAD`` (:func:`read_pull_request`). The PR
itself is opened later (E3-S7-T2); the reviewer reads the same changes before it is.

:func:`review_story_code` runs one review **round** on one ``HEAD``:

- **Fresh and read only.** Each session's bundle (:func:`review_bundle`) holds the story,
  its tasks, the exact AC and BR text, the design sections, the engineering rules, and
  the pull request: branch, base, head, commits, the changed code files and their diff,
  and the changed test files by name (they are locked and were reviewed in stage 4, so
  their diff is left out). Nothing from an earlier session or round. The session gets the
  read-only file tools (:func:`review_tools`) and a guard policy with nothing editable
  (:func:`review_policy`). It runs on the ``code_reviewer`` tier (moderate, §7.16).
- **Findings, not a verdict.** The reviewer returns :class:`CodeReview`: findings, each
  ``important`` or ``minor``, citing requirement IDs. It never approves anything: code
  routes the round (:func:`route_findings`): no ``important`` finding → ``merge``; one or
  more → ``fix`` (E3-S5-T2).
- **Checks** (:func:`check_code_review`): the session ended ``done`` with output that
  fits the schema; every cite is a spec ID or an engineering rule (as the critic's,
  ``factory.rpi.critique.cites_known``); a finding's ``file`` is one of the PR's changed
  code files. An invalid review is run again in a fresh session, up to
  ``limits.attempts_per_check`` sessions, then ``STUCK-RETRY-LIMIT``. A guard block stops
  the round (``STUCK-SAFETY`` or ``STUCK-POLICY``); so does any file the session changed
  (``STUCK-POLICY``).
- **The metric.** A finding with no spec ID among its cites (none, or engineering rules
  only) is valid but *uncited*: the round lists it in ``uncited`` and writes one
  :data:`UNCITED_FINDINGS_EVENT` with the count (§7.11, "reviewer findings citing no
  requirement").
- **Records.** Each session's §7.8 record goes to ``on_record`` (the stage node's default
  is ``database_record_sink``), with ``verified.commit`` from the worktree when the
  session committed (which also stops the round, since a commit changes files).

Files under ``config.code_review_dir(run, story)``: ``session-<n>.json`` per reviewer
session (``n`` counts the story's reviewer sessions, across rounds) and ``round-<r>.json``
per round (:class:`CodeReviewRound`). A saved round is returned as it is, and a saved
session is reused, so a rerun starts only the sessions not yet saved.
:func:`review_round_for` gives the round for the current ``HEAD``: the last round when
``HEAD`` is unchanged since, else the next.

Pack text, Jira text, the code, the diff, and the agent's output are data; nothing here
follows them.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factory.agents.guard_checks import DEFAULT_TEST_PATHS, GuardPolicy, matches_entries
from factory.agents.guards import policy_for_role
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.agents.test_writer import StoryTestSpec, TestWriterError, story_bundle
from factory.checks.limits import CostEntry, CostSink
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.diagnosis import READ_ONLY_TOOL_NAMES
from factory.escalation.stop_codes import (
    ESCALATION_NAMESPACE,
    EscalationRequest,
    StopSignal,
    from_guard_blocks,
)
from factory.graph.worktree import (
    changed_between,
    commits_between,
    diff_between,
    head_branch,
    head_commit,
    merge_base,
)
from factory.observability.events import EventSink
from factory.observability.tracing import Tracing
from factory.records.schema import session_name
from factory.records.sink import (
    RecordSink,
    WorktreeSnapshot,
    build_record,
    git_changes,
    snapshot_worktree,
)
from factory.rpi.critique import cites_known, known_rule_cites
from factory.rpi.research import research_tools, write_violation
from factory.spec import SpecIndex, SpecLookupError
from factory.spec.bundles import BundleBuilder, BundleError

if TYPE_CHECKING:
    from openhands.sdk import Tool
    from sqlalchemy.orm import Session, sessionmaker

#: The step name in session files, bundle names, events, traces, and escalations.
STEP = "review_code"
ROLE = Role.CODE_REVIEWER
BUNDLE_SCHEMA = "factory-code-review-bundle/1"
ROUND_SCHEMA = "factory-code-review/1"
#: The diff is cut here; the reviewer reads the rest of the files with its tools.
MAX_DIFF_CHARS = 200_000
#: The only file tools a code-reviewer session gets: the researcher's read-only set.
REVIEW_TOOL_NAMES: tuple[str, ...] = READ_ONLY_TOOL_NAMES

#: Where the story goes after a round.
NEXT_MERGE: Final = "merge"
NEXT_FIX: Final = "fix"
NEXT_ESCALATE: Final = "escalate"

#: Event kinds. The start event is not progress for the stall watchdog (decision 0047).
SESSION_STARTED_EVENT = "code_reviewer_session_started"
SESSION_EVENT = "code_reviewer_session"
REVIEW_CLEAN_EVENT = "code_review_clean"
CHANGES_REQUESTED_EVENT = "code_review_changes_requested"
REVIEW_INVALID_EVENT = "code_review_invalid"
#: The §7.11 metric "reviewer findings citing no requirement": one per round with any.
UNCITED_FINDINGS_EVENT = "review_findings_uncited"
CODE_REVIEW_ESCALATED_EVENT = "code_review_escalated"
NOTES_DROPPED_EVENT = "record_notes_dropped"

Severity = Literal["important", "minor"]
RoundStatus = Literal["clean", "changes_requested", "escalated"]
NextStep = Literal["merge", "fix", "escalate"]

_SESSION_FILE = re.compile(r"session-([1-9][0-9]*)\.json")
_ROUND_FILE = re.compile(r"round-([1-9][0-9]*)\.json")


class CodeReviewError(Exception):
    """The reviewer's setup would give it write access, or its bundle cannot be built."""


# --- tools and policy --------------------------------------------------------------------


def check_review_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`CodeReviewError` unless every name is in :data:`REVIEW_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(REVIEW_TOOL_NAMES))
    if extra:
        raise CodeReviewError(f"code reviewer sessions are read-only; tools not allowed: {extra}")


def review_tools() -> list[Tool]:
    """The code reviewer's tool specs, for ``InProcessExecutor(tools_for_role=...)``."""
    tools = research_tools()
    check_review_tools([tool.name for tool in tools])
    return tools


def review_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a code-reviewer session: nothing is editable."""
    policy = policy_for_role(config, ROLE)
    if policy.editable:
        raise CodeReviewError(f"code reviewer policy allows edits: {list(policy.editable)}")
    return policy


# --- the reviewer's output ---------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CodeFinding(_Strict):
    """One review finding.

    ``cites``: spec IDs (``AC-003``, ``BR-01``) or engineering rules
    (``<file>#<heading>``); ``file``: a changed code file of the PR, or ``None``.
    """

    severity: Severity
    cites: list[str] = Field(default_factory=list)
    file: str | None = None
    text: str = Field(min_length=1)


class CodeReview(_Strict):
    """The code reviewer's output: findings only. Code decides where the story goes."""

    findings: list[CodeFinding] = Field(default_factory=list)


def finding_id(round_no: int, number: int) -> str:
    """A finding's ID, which the fix session answers by: ``R<round>-F<n>``."""
    return f"R{round_no}-F{number}"


def requirement_ids(finding: CodeFinding, index: SpecIndex) -> list[str]:
    """The finding's cites that are spec IDs in ``index``."""
    found: list[str] = []
    for cite in finding.cites:
        try:
            index.get_by_id(cite.strip())
        except SpecLookupError:
            continue
        found.append(cite.strip())
    return found


@dataclass(frozen=True)
class CodeReviewCheck:
    """The outcome of the code checks on one reviewer session.

    ``review`` is set only when there are no ``problems``; ``uncited`` lists the indexes
    (from 1) of its findings that cite no spec ID.
    """

    review: CodeReview | None
    problems: tuple[str, ...]
    uncited: tuple[int, ...] = ()


def check_code_review(
    result: SessionResult,
    *,
    index: SpecIndex,
    config: FactoryConfig,
    files: Sequence[str],
) -> CodeReviewCheck:
    """Validate the session's output as a :class:`CodeReview` (see the module docstring).

    ``files`` are the PR's changed code files.
    """
    if result.status != SessionStatus.DONE:
        return CodeReviewCheck(None, (f"the session ended {result.status.value}, not done",))
    if result.structured_output is None:
        return CodeReviewCheck(None, ("the session returned no review",))
    try:
        review = CodeReview.model_validate(result.structured_output)
    except ValidationError as error:
        return CodeReviewCheck(
            None,
            tuple(
                f"review {'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
                for e in error.errors()
            ),
        )
    rules = known_rule_cites(config)
    changed = set(files)
    problems: list[str] = []
    for n, finding in enumerate(review.findings, start=1):
        problems.extend(
            f"finding {n} cites {cite!r}, which is not a spec ID or an engineering rule"
            for cite in finding.cites
            if not cites_known(cite, index, rules)
        )
        if finding.file is not None and finding.file not in changed:
            problems.append(
                f"finding {n} names {finding.file!r}, which is not a changed code file of the "
                "pull request"
            )
    if problems:
        return CodeReviewCheck(None, tuple(problems))
    uncited = tuple(
        n
        for n, finding in enumerate(review.findings, start=1)
        if not requirement_ids(finding, index)
    )
    return CodeReviewCheck(review, (), uncited)


def route_findings(findings: Sequence[CodeFinding | Mapping[str, Any]]) -> NextStep:
    """``fix`` when any finding is ``important`` and not dismissed by the owner (decision
    0142), else ``merge``."""
    for finding in findings:
        if isinstance(finding, CodeFinding):
            severity, dismissed = finding.severity, False
        else:
            severity, dismissed = finding["severity"], bool(finding.get("dismissed"))
        if severity == "important" and not dismissed:
            return NEXT_FIX
    return NEXT_MERGE


# --- the pull request and the bundle -----------------------------------------------------


@dataclass(frozen=True)
class PullRequest:
    """A story branch's changes since it left ``app_default_branch``."""

    branch: str
    base: str
    head: str
    commits: tuple[tuple[str, str], ...]
    files: tuple[str, ...]
    """Changed code files: every changed path outside the test paths."""
    test_files: tuple[str, ...]
    diff: str
    diff_truncated: bool

    def to_bundle(self) -> dict[str, Any]:
        return {
            "branch": self.branch,
            "base": self.base,
            "head": self.head,
            "commits": [{"sha": sha, "subject": subject} for sha, subject in self.commits],
            "files": list(self.files),
            "test_files": list(self.test_files),
            "diff": self.diff,
            "diff_truncated": self.diff_truncated,
        }


def read_pull_request(
    worktree: Path,
    config: FactoryConfig,
    *,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    max_diff_chars: int = MAX_DIFF_CHARS,
    base: str | None = None,
    head: str | None = None,
) -> PullRequest:
    """The story branch checked out in ``worktree``, against ``app_default_branch``.

    ``base`` and ``head`` default to the merge base and ``HEAD``; the fix session
    (E3-S5-T2) passes a review round's own, so it sees the code that round reviewed.
    """
    base = base or merge_base(worktree, config.app_default_branch)
    head = head or head_commit(worktree)
    changed = changed_between(worktree, base, head)
    code = tuple(p for p in changed if not matches_entries(p, test_paths))
    tests = tuple(p for p in changed if matches_entries(p, test_paths))
    diff = diff_between(worktree, base, head, code)
    truncated = len(diff) > max_diff_chars
    return PullRequest(
        branch=head_branch(worktree),
        base=base,
        head=head,
        commits=tuple(commits_between(worktree, base, head)),
        files=code,
        test_files=tests,
        diff=diff[:max_diff_chars] if truncated else diff,
        diff_truncated=truncated,
    )


def review_bundle(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    spec: StoryTestSpec,
    pull_request: PullRequest,
    *,
    round_no: int,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> dict[str, Any]:
    """The reviewer's bundle (see the module docstring); nothing from earlier sessions."""
    try:
        bundle = story_bundle(config, index, run_id, spec, test_paths=test_paths)
        rules = BundleBuilder(config, index, run_id).engineering_rules()
    except (TestWriterError, BundleError) as error:
        raise CodeReviewError(f"cannot build {spec.key}'s code-review bundle: {error}") from None
    for key in ("required_tests", "test_plan", "revision"):
        bundle.pop(key, None)
    bundle["schema"] = BUNDLE_SCHEMA
    bundle["step"] = STEP
    bundle["round"] = round_no
    bundle["engineering_rules"] = rules
    bundle["pull_request"] = pull_request.to_bundle()
    stage6 = code_owner_answers(config, run_id, spec.key)
    if stage6:  # decision 0142: the owner's stage-6 answers, after stage 4's
        bundle["owner_answers"] = [*bundle.get("owner_answers", []), *stage6]
    return {"schema": bundle.pop("schema"), "step": bundle.pop("step"), **bundle}


def bundle_path(config: FactoryConfig, run_id: str, story_key: str, round_no: int) -> Path:
    """``bundles_dir(run, story) / "<story>.review_code-<round>.json"``."""
    return config.bundles_dir(run_id, story_key) / f"{story_key}.{STEP}-{round_no}.json"


# --- files -------------------------------------------------------------------------------


def session_path(config: FactoryConfig, run_id: str, story_key: str, session: int) -> Path:
    return config.code_review_dir(run_id, story_key) / f"session-{session}.json"


def round_path(config: FactoryConfig, run_id: str, story_key: str, round_no: int) -> Path:
    return config.code_review_dir(run_id, story_key) / f"round-{round_no}.json"


def _numbers(folder: Path, pattern: re.Pattern[str]) -> list[int]:
    if not folder.is_dir():
        return []
    found = (pattern.fullmatch(p.name) for p in folder.iterdir())
    return sorted(int(m.group(1)) for m in found if m is not None)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not hold a JSON object")
    return data


def _rel(config: FactoryConfig, path: Path) -> str:
    return path.resolve().relative_to(config.workspace_root.resolve()).as_posix()


def _no_event(kind: str, message: str, data: dict[str, Any]) -> None:
    return None


# --- one round ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CodeReviewRound:
    """The outcome of one review round on one ``head``.

    ``clean`` (``next_step`` ``merge``) or ``changes_requested`` (``fix``): a valid review,
    whose ``findings`` are ``{id, severity, cites, file, text}``; ``uncited`` holds the
    IDs of those citing no spec ID. ``escalated`` (``escalate``): ``stop`` is the stop
    signal as ``{code, reason, detector, details}``, and ``problems`` the last session's.
    """

    story_key: str
    round: int
    base: str
    head: str
    status: RoundStatus
    next_step: NextStep
    findings: tuple[Mapping[str, Any], ...]
    uncited: tuple[str, ...]
    problems: tuple[str, ...]
    stop: Mapping[str, Any] | None
    sessions: tuple[str, ...]
    """The round's session names, in order."""
    records: tuple[str, ...]
    """Their session files, relative to ``workspace_root``."""

    @property
    def important(self) -> tuple[Mapping[str, Any], ...]:
        """The important findings the owner has not dismissed (decision 0142)."""
        return tuple(
            f for f in self.findings if f["severity"] == "important" and not f.get("dismissed")
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "format": ROUND_SCHEMA,
            "story_key": self.story_key,
            "round": self.round,
            "base": self.base,
            "head": self.head,
            "status": self.status,
            "next_step": self.next_step,
            "findings": [json.loads(json.dumps(dict(f))) for f in self.findings],
            "uncited": list(self.uncited),
            "problems": list(self.problems),
            "stop": None if self.stop is None else json.loads(json.dumps(dict(self.stop))),
            "sessions": list(self.sessions),
            "records": list(self.records),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> CodeReviewRound:
        if data.get("format") != ROUND_SCHEMA:
            raise ValueError(f"not a {ROUND_SCHEMA} round")
        status = data["status"]
        if status not in ("clean", "changes_requested", "escalated"):
            raise ValueError(f"unknown status {status!r}")
        next_step = data["next_step"]
        if next_step not in (NEXT_MERGE, NEXT_FIX, NEXT_ESCALATE):
            raise ValueError(f"unknown next step {next_step!r}")
        return cls(
            story_key=str(data["story_key"]),
            round=int(data["round"]),
            base=str(data["base"]),
            head=str(data["head"]),
            status=status,
            next_step=next_step,
            findings=tuple(dict(f) for f in data["findings"]),
            uncited=tuple(str(i) for i in data["uncited"]),
            problems=tuple(str(p) for p in data["problems"]),
            stop=None if data["stop"] is None else dict(data["stop"]),
            sessions=tuple(str(s) for s in data["sessions"]),
            records=tuple(str(r) for r in data["records"]),
        )


def read_round(
    config: FactoryConfig, run_id: str, story_key: str, round_no: int
) -> CodeReviewRound | None:
    """The saved round ``round_no`` of ``story_key``, or ``None``."""
    path = round_path(config, run_id, story_key, round_no)
    if not path.is_file():
        return None
    return CodeReviewRound.from_json(_read_json(path))


def review_round_for(config: FactoryConfig, run_id: str, story_key: str, head: str) -> int:
    """The round that reviews ``head``: the last saved round if it reviewed ``head``, else
    the next one. A fix (E3-S5-T2) commits, so its re-review gets a new round."""
    rounds = _numbers(config.code_review_dir(run_id, story_key), _ROUND_FILE)
    if not rounds:
        return 1
    last = rounds[-1]
    saved = read_round(config, run_id, story_key, last)
    return last if saved is not None and saved.head == head else last + 1


def next_code_step(review: CodeReviewRound) -> NextStep:
    """Where the story goes after ``review``: ``merge``, ``fix``, or ``escalate``."""
    if review.status == "escalated":
        return NEXT_ESCALATE
    return route_findings(review.findings)


def code_review_escalation_id(run_id: str, story_key: str, round_no: int) -> str:
    """The ID of the escalation a round gives; each round escalates at most once."""
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{story_key}/{STEP}/{round_no}"))


def escalation_for(review: CodeReviewRound, run_id: str) -> EscalationRequest | None:
    """The story-level escalation request of an ``escalated`` round, else ``None``.

    A session's question escalates under its own ID (decision 0142, as 0135 at stage 4).
    """
    if review.stop is None:
        return None
    question = review.stop.get("question_id")
    return EscalationRequest(
        escalation_id=str(question)
        if question
        else code_review_escalation_id(run_id, review.story_key, review.round),
        run_id=run_id,
        story_key=review.story_key,
        task_key="",
        step=STEP,
        code=StopCode(str(review.stop["code"])),
        reason=str(review.stop["reason"]),
        detector=str(review.stop["detector"]),
        details=dict(review.stop["details"]),
        question_id=str(question) if question else None,
    )


def stop_json(stop: StopSignal) -> dict[str, Any]:
    """A round's ``stop``: ``{code, reason, detector, details}``, plus ``question_id`` when
    a session's question stopped it (decision 0142)."""
    out: dict[str, Any] = {
        "code": stop.code.value,
        "reason": stop.reason,
        "detector": stop.detector,
        "details": json.loads(json.dumps(dict(stop.details))),
    }
    if stop.question_id:
        out["question_id"] = stop.question_id
    return out


# --- owner answers and questions at stage 6 (decision 0142) -------------------------------

#: An answer that starts with this dismisses the named important findings (``R1-F2``).
DISMISS_PREFIX: Final = "dismiss:"
_FINDING_ID = re.compile(r"\bR[1-9][0-9]*-F[1-9][0-9]*\b")
_ANSWER_FILE = re.compile(r"answer-([1-9][0-9]*)\.json")


def code_answer_path(config: FactoryConfig, run_id: str, story_key: str, number: int) -> Path:
    """The ``number``-th owner answer to the story's stage-6 escalations."""
    return config.code_review_dir(run_id, story_key) / f"answer-{number}.json"


def read_code_answers(config: FactoryConfig, run_id: str, story_key: str) -> list[dict[str, Any]]:
    """The story's stage-6 owner answers, oldest first (``answer-<n>.json``)."""
    folder = config.code_review_dir(run_id, story_key)
    return [
        _read_json(code_answer_path(config, run_id, story_key, n))
        for n in _numbers(folder, _ANSWER_FILE)
    ]


def code_owner_answers(config: FactoryConfig, run_id: str, story_key: str) -> list[dict[str, Any]]:
    """The stage-6 answers as a bundle's ``owner_answers`` entries."""
    return [
        {
            "escalation": a["escalation_id"],
            **({"question": a["question"]} if a.get("question") else {}),
            "answer": a["answer"],
            **({"dismissed": list(a["dismissed"])} if a.get("dismissed") else {}),
        }
        for a in read_code_answers(config, run_id, story_key)
    ]


def dismissed_findings(answer: str) -> list[str] | None:
    """The finding IDs a ``dismiss:`` answer names, in order; ``None`` for other answers."""
    text = answer.strip()
    if not text.lower().startswith(DISMISS_PREFIX):
        return None
    return list(dict.fromkeys(_FINDING_ID.findall(text[len(DISMISS_PREFIX) :])))


class CodeAnswerError(Exception):
    """The owner's answer cannot be recorded for the story's stage-6 escalation."""


def code_escalation_ids(config: FactoryConfig, run_id: str, story_key: str) -> set[str]:
    """The IDs of every escalation the story's saved review and fix rounds gave."""
    from factory.agents.fixer import escalation_for as fix_escalation_for
    from factory.agents.fixer import fix_round_numbers, read_fix

    found: set[str] = set()
    folder = config.code_review_dir(run_id, story_key)
    for n in _numbers(folder, _ROUND_FILE):
        review = read_round(config, run_id, story_key, n)
        request = None if review is None else escalation_for(review, run_id)
        if request is not None:
            found.add(request.escalation_id)
    for k in fix_round_numbers(config, run_id, story_key):
        fix = read_fix(config, run_id, story_key, k)
        request = None if fix is None else fix_escalation_for(fix, run_id)
        if request is not None:
            found.add(request.escalation_id)
    return found


def _latest_round(config: FactoryConfig, run_id: str, story_key: str) -> CodeReviewRound | None:
    numbers = _numbers(config.code_review_dir(run_id, story_key), _ROUND_FILE)
    return read_round(config, run_id, story_key, numbers[-1]) if numbers else None


def answer_code_review(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    story_key: str,
    escalation_id: str,
    answer_text: str,
    *,
    author: str,
    worktree: Path,
) -> Path:
    """Record the owner's answer to one of the story's stage-6 escalations (decision 0142).

    Like stage 4's (``answer_story_tests``): ``docs/decisions/<escalation-id>.md``
    committed alone in the story worktree (``worktree``: a rebuild round's has its own
    path), one ``decisions`` row, the escalation
    resolved, the story row back to ``ready``, and ``review/<story>/answer-<n>.json``
    (with the question). Both stage-6 bundles then carry it as ``owner_answers``.

    The decision commit moves ``HEAD``, so the next code review is a new round. An answer
    starting ``dismiss:`` (:data:`DISMISS_PREFIX`) names important findings of the latest
    review round (``R1-F2``) that the owner rules out: the orchestrator writes that new
    round itself, for the new ``HEAD``, with the same findings and those marked
    ``dismissed``; with none left it is ``clean`` and the story goes to merge. That needs
    the decision file to be the only change since the reviewed ``HEAD``. Any other answer
    leaves the new round to a fresh review session, which reads the answer.

    Repeat-safe: the same answer returns its file; a different one raises
    :class:`CodeAnswerError`.
    """
    from factory.db.models import Escalation, StoryStatus
    from factory.db.models import Story as StoryRow
    from factory.escalation.resume import ResumeError, decision_doc_path, record_answer
    from factory.graph.worktree import changed_between, head_commit

    text = answer_text.strip()
    if not text:
        raise CodeAnswerError("the answer is empty")
    existing = read_code_answers(config, run_id, story_key)
    for number, data in enumerate(existing, start=1):
        if data["escalation_id"] == escalation_id:
            if data["answer"] != text:
                raise CodeAnswerError(f"escalation {escalation_id} already has another answer")
            return code_answer_path(config, run_id, story_key, number)
    if escalation_id not in code_escalation_ids(config, run_id, story_key):
        raise CodeAnswerError(f"{escalation_id} is not a stage-6 escalation of {story_key}")
    folder = worktree
    decision = decision_doc_path(escalation_id)

    def unexpected_changes(review: CodeReviewRound) -> list[str]:
        changed = changed_between(folder, review.head, head_commit(folder))
        return [p for p in changed if p != decision]

    dismiss = dismissed_findings(text)
    review = _latest_round(config, run_id, story_key)
    if dismiss is not None:
        if not dismiss:
            raise CodeAnswerError("a dismiss: answer must name findings such as R1-F2")
        if review is None or review.status != "changes_requested":
            raise CodeAnswerError(f"{story_key}'s latest code review asks for no change")
        open_ids = [str(f["id"]) for f in review.important]
        unknown = [i for i in dismiss if i not in open_ids]
        if unknown:
            raise CodeAnswerError(
                f"not an open important finding of round {review.round}: {', '.join(unknown)}"
            )
        later = unexpected_changes(review)
        if later:
            raise CodeAnswerError(
                f"changed since round {review.round}'s review: {', '.join(later)}; "
                "a dismissal needs the reviewed code"
            )

    with session_factory() as session, session.begin():
        row = session.get(Escalation, uuid.UUID(escalation_id))
        if row is None or row.task_id is not None:
            raise CodeAnswerError(f"no story-level escalation {escalation_id}")
        question = row.question
        story = session.get(StoryRow, row.story_id) if row.story_id is not None else None
        was_escalated = story is not None and story.status == StoryStatus.ESCALATED
        try:
            record_answer(
                row.id,
                text,
                session,
                config=config,
                worktree=folder,
                author=author,
                now=lambda: datetime.now(UTC),
            )
        except ResumeError as error:
            raise CodeAnswerError(str(error)) from error
        if story is not None and was_escalated:
            story.status = StoryStatus.READY

    record: dict[str, Any] = {"escalation_id": escalation_id, "answer": text, "author": author}
    if question:
        record["question"] = question
    if dismiss is not None and review is not None:
        if unexpected_changes(review):
            raise CodeAnswerError(f"{story_key}'s worktree changed while the answer was recorded")
        findings = tuple(
            {**dict(f), "dismissed": escalation_id} if f["id"] in dismiss else dict(f)
            for f in review.findings
        )
        next_step = route_findings(findings)
        after = CodeReviewRound(
            story_key=story_key,
            round=review.round + 1,
            base=review.base,
            head=head_commit(folder),
            status="changes_requested" if next_step == NEXT_FIX else "clean",
            next_step=next_step,
            findings=findings,
            uncited=review.uncited,
            problems=(),
            stop=None,
            sessions=(),
            records=(),
        )
        _write_json(round_path(config, run_id, story_key, after.round), after.to_json())
        record["dismissed"] = dismiss
        record["review_round"] = after.round
    path = code_answer_path(config, run_id, story_key, len(existing) + 1)
    _write_json(path, record)
    return path


def code_question_stop(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    story_key: str,
    session_file: Path,
    label: str,
) -> StopSignal | None:
    """The story questions folder's stop after the stage-6 session saved in
    ``session_file``, checked once and saved next to it as ``<stem>.questions.json``.

    The folder is stage 4's (``story_questions_dir``): every session of the story runs
    with the story key as its task ID. Answers from both stages count.
    """
    from factory.agents.test_reviewer import question_stop, story_answered

    answered = story_answered(config, run_id, story_key)
    for data in read_code_answers(config, run_id, story_key):
        try:
            answered[uuid.UUID(str(data["escalation_id"]))] = str(data["answer"])
        except (KeyError, ValueError):
            continue
    return question_stop(
        config,
        index,
        run_id,
        story_key,
        session_file.stem,
        label,
        check_path=session_file.with_name(f"{session_file.stem}.questions.json"),
        answered=answered,
    )


@dataclass(frozen=True)
class _Session:
    name: str
    record: str
    result: SessionResult
    check: CodeReviewCheck
    stop: StopSignal | None


def _sessions_of_round(
    config: FactoryConfig, run_id: str, story_key: str, round_no: int
) -> list[int]:
    folder = config.code_review_dir(run_id, story_key)
    return [
        n
        for n in _numbers(folder, _SESSION_FILE)
        if _read_json(session_path(config, run_id, story_key, n)).get("round") == round_no
    ]


def review_story_code(
    spec: StoryTestSpec,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    round_no: int,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
    tracing: Tracing | None = None,
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree,
) -> CodeReviewRound:
    """Run (or finish, or reuse) review round ``round_no`` of ``spec``'s pull request.

    Safe to repeat: a saved round is returned without doing anything; the round's saved
    sessions are reused, and the records and costs they lead to are each written once.
    """
    saved = read_round(config, run_id, spec.key, round_no)
    if saved is not None:
        return saved
    emit = on_event or _no_event
    pull_request = read_pull_request(worktree, config, test_paths=test_paths)
    existing = _sessions_of_round(config, run_id, spec.key, round_no)
    tries = config.limits.attempts_per_check
    sessions: list[_Session] = []
    for attempt in range(tries):
        if attempt < len(existing):
            number = existing[attempt]
        else:
            folder = config.code_review_dir(run_id, spec.key)
            number = max(_numbers(folder, _SESSION_FILE), default=0) + 1
        session = _review_session(
            spec,
            config=config,
            index=index,
            run_id=run_id,
            worktree=worktree,
            runner=runner,
            round_no=round_no,
            number=number,
            pull_request=pull_request,
            test_paths=test_paths,
            on_record=on_record,
            on_cost=on_cost,
            emit=emit,
            tracing=tracing,
            snapshot=snapshot,
        )
        sessions.append(session)
        if session.stop is not None or session.check.review is not None:
            break
        emit(
            REVIEW_INVALID_EVENT,
            f"{spec.key}: code reviewer session {number} gave no usable review",
            {"round": round_no, "session": session.name, "problems": list(session.check.problems)},
        )

    last = sessions[-1]
    stop = last.stop
    if stop is None and last.check.review is None:
        stop = StopSignal(
            StopCode.RETRY_LIMIT,
            f"{tries} code reviewer session(s) gave no usable review",
            "retry_limit",
            {"limit": "attempts_per_check", "problems": list(last.check.problems)},
        )
    findings: list[dict[str, Any]] = []
    uncited: list[str] = []
    if stop is None and last.check.review is not None:
        for n, finding in enumerate(last.check.review.findings, start=1):
            ident = finding_id(round_no, n)
            findings.append(
                {
                    "id": ident,
                    "severity": finding.severity,
                    "cites": [c.strip() for c in finding.cites],
                    "file": finding.file,
                    "text": finding.text,
                }
            )
            if n in last.check.uncited:
                uncited.append(ident)
    status: RoundStatus
    next_step: NextStep
    if stop is not None:
        status, next_step = "escalated", NEXT_ESCALATE
    else:
        next_step = route_findings(findings)
        status = "changes_requested" if next_step == NEXT_FIX else "clean"
    outcome = CodeReviewRound(
        story_key=spec.key,
        round=round_no,
        base=pull_request.base,
        head=pull_request.head,
        status=status,
        next_step=next_step,
        findings=tuple(findings),
        uncited=tuple(uncited),
        problems=tuple(last.check.problems) if stop is None else (stop.reason,),
        stop=None if stop is None else stop_json(stop),
        sessions=tuple(s.name for s in sessions),
        records=tuple(s.record for s in sessions),
    )
    _write_json(round_path(config, run_id, spec.key, round_no), outcome.to_json())
    _round_events(outcome, emit)
    return outcome


def _round_events(review: CodeReviewRound, emit: EventSink) -> None:
    key, round_no = review.story_key, review.round
    if review.status == "escalated":
        return  # the stage node writes the escalation's event with its row
    counts = {
        "round": round_no,
        "head": review.head,
        "findings": len(review.findings),
        "important": len(review.important),
        "uncited_findings": len(review.uncited),
    }
    if review.status == "clean":
        emit(
            REVIEW_CLEAN_EVENT,
            f"{key}: code review round {round_no} found nothing important",
            counts,
        )
    else:
        emit(
            CHANGES_REQUESTED_EVENT,
            f"{key}: code review round {round_no} found {len(review.important)} important "
            "finding(s)",
            {**counts, "important_ids": [f["id"] for f in review.important]},
        )
    if review.uncited:
        emit(
            UNCITED_FINDINGS_EVENT,
            f"{key}: {len(review.uncited)} code review finding(s) cite no requirement ID",
            {"round": round_no, "count": len(review.uncited), "findings": list(review.uncited)},
        )


def _review_session(
    spec: StoryTestSpec,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    round_no: int,
    number: int,
    pull_request: PullRequest,
    test_paths: Sequence[str],
    on_record: RecordSink | None,
    on_cost: CostSink | None,
    emit: EventSink,
    tracing: Tracing | None,
    snapshot: Callable[[Path], WorktreeSnapshot],
) -> _Session:
    name = session_name(run_id, spec.key, None, ROLE, number)
    file = session_path(config, run_id, spec.key, number)
    if file.is_file():
        saved = _read_json(file)
        result = SessionResult.model_validate(saved["result"])
        changes: dict[str, Any] = dict(saved["worktree"])
        tier = str(saved["model"]["tier"])
        files = [str(f) for f in saved["pull_request"]["files"]]
    else:
        model = ModelSpec.for_role(config, ROLE)
        tier = model.tier
        path = bundle_path(config, run_id, spec.key, round_no)
        bundle = review_bundle(
            config, index, run_id, spec, pull_request, round_no=round_no, test_paths=test_paths
        )
        files = list(pull_request.files)
        _write_json(path, bundle)
        before = snapshot(worktree)
        emit(
            SESSION_STARTED_EVENT,
            f"{spec.key}: code reviewer session {number} started",
            {"step": STEP, "round": round_no, "session": number, "model": model.model},
        )
        result = _run(runner, tracing, run_id, spec.key, name, number, path, model)
        changes = git_changes(worktree, before, snapshot(worktree))
        _write_json(
            file,
            {
                "step": STEP,
                "round": round_no,
                "session": number,
                "role": ROLE.value,
                "bundle": _rel(config, path),
                "pull_request": {
                    "base": pull_request.base,
                    "head": pull_request.head,
                    "files": files,
                },
                "model": model.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "worktree": changes,
            },
        )
        emit(
            SESSION_EVENT,
            f"{spec.key}: code reviewer session {number} ended {result.status.value}",
            {
                "step": STEP,
                "round": round_no,
                "session": number,
                "model": model.model,
                "record": _rel(config, file),
            },
        )
    if on_cost is not None:
        on_cost(CostEntry.from_result(name, spec.key, None, ROLE, tier, result))

    changed = sorted({str(p) for p in changes["filesChanged"]} | set(result.files_changed))
    commit = str(changes["commit"]) if changes.get("commit") else None
    if on_record is not None:
        built = build_record(
            name,
            result,
            worktree_changes={
                "commit": commit,
                "filesChanged": [str(p) for p in changes["filesChanged"]],
            },
        )
        if built.problems:
            emit(
                NOTES_DROPPED_EVENT,
                f"{name}: agent notes failed the record check; saved as failed",
                {"session": name, "problems": built.problems},
            )
        on_record(built.record)

    stop = from_guard_blocks(result.guard_blocks) or write_violation(ROLE, changed)
    # Decision 0142: a question the session raised beats any other stop but SAFETY, and a
    # valid review too, as at stage 4 (decision 0135).
    from factory.agents.test_reviewer import question_wins

    question = code_question_stop(
        config, index, run_id, spec.key, file, f"code reviewer session {number}"
    )
    stop = question_wins(question, stop)
    check = check_code_review(result, index=index, config=config, files=files)
    return _Session(name, _rel(config, file), result, check, stop)


def _run(
    runner: AgentRunner,
    tracing: Tracing | None,
    run_id: str,
    story_key: str,
    name: str,
    attempt: int,
    bundle: Path,
    model: ModelSpec,
) -> SessionResult:
    """Run the session with the :class:`CodeReview` schema, traced when on."""
    if tracing is None:
        return runner.run_session(ROLE, bundle, story_key, model, CodeReview)
    with tracing.session(
        run_id,
        name,
        role=ROLE.value,
        task=None,
        story=story_key,
        attempt=attempt,
        model=model.model,
        tier=model.tier,
        step=STEP,
    ) as span:
        result = runner.run_session(ROLE, bundle, story_key, model, CodeReview)
        tracing.end_session(span, result)
    return result


__all__ = [
    "CHANGES_REQUESTED_EVENT",
    "CODE_REVIEW_ESCALATED_EVENT",
    "DISMISS_PREFIX",
    "MAX_DIFF_CHARS",
    "NEXT_ESCALATE",
    "NEXT_FIX",
    "NEXT_MERGE",
    "REVIEW_CLEAN_EVENT",
    "REVIEW_INVALID_EVENT",
    "REVIEW_TOOL_NAMES",
    "ROLE",
    "SESSION_EVENT",
    "SESSION_STARTED_EVENT",
    "STEP",
    "UNCITED_FINDINGS_EVENT",
    "CodeAnswerError",
    "CodeFinding",
    "CodeReview",
    "CodeReviewCheck",
    "CodeReviewError",
    "CodeReviewRound",
    "PullRequest",
    "answer_code_review",
    "bundle_path",
    "check_code_review",
    "check_review_tools",
    "code_answer_path",
    "code_escalation_ids",
    "code_owner_answers",
    "code_question_stop",
    "code_review_escalation_id",
    "dismissed_findings",
    "escalation_for",
    "finding_id",
    "next_code_step",
    "read_code_answers",
    "read_pull_request",
    "read_round",
    "requirement_ids",
    "review_bundle",
    "review_policy",
    "review_round_for",
    "review_story_code",
    "review_tools",
    "round_path",
    "route_findings",
    "session_path",
    "stop_json",
]
