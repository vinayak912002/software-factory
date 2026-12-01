"""The fix session: one round of the code reviewer's findings (brief §7.6, §7.10; decision 0069).

A code-review round that ends ``changes_requested`` (decision 0068) sends the story to a
**fix round**. :func:`fix_story_code` runs it:

- **Which round.** Fix round ``k`` answers one review round (:func:`fix_round_for`); the
  saved files say which, so a rerun reuses the round. The fix's commit moves ``HEAD``, so
  the next code review is a new review round by itself (``review_round_for``).
- **The cap.** Fix rounds count as attempts (§7.10, "builder and reviewer disagree for 3
  rounds"): once ``limits.attempts_per_check`` fix rounds have been committed, a review
  that still has important findings escalates the story with ``STUCK-RETRY-LIMIT``
  (``details.limit: fix_rounds``) and no further session starts.
- **Same permissions as implementation.** The session runs as ``Role.FIX`` on its tier
  (``cheap`` in the template, §7.16) with the implementer's tools (:func:`fix_tools`).
  Its guard policy (:func:`fix_policy`) makes the pull request's changed code files
  editable, keeps the tests locked, and blocks test runs. A changed file outside them
  (git's diff and the runner's ``files_changed``) stops the round with ``STUCK-POLICY``
  (:func:`outside_files`); so does a rewritten branch. A guard block gives
  ``STUCK-SAFETY`` or ``STUCK-POLICY``. None of these is retried.
- **The bundle** (:func:`fix_bundle`): the story, its tasks, the AC and BR text, the
  design sections, the engineering rules, the pull request as the review round saw it,
  ``editable_files``, and the round's ``important`` findings, each with its ID
  ``R<round>-F<n>``. Minor findings are left out: they do not block the merge.
- **The report** (:class:`FixReport`, checked by :func:`check_fix_report`): one answer
  per important finding, by ID, with the requirement IDs the change serves and what was
  changed. A session that is not ``done``, returns no valid report, or changes none of
  the editable files is a failed try: a ``fix_invalid`` event and a new session, up to
  ``limits.attempts_per_check``, then ``STUCK-RETRY-LIMIT``.
- **The commit.** The orchestrator commits, as for a task (decision 0067): the changed
  editable files alone, on top of the reviewed ``HEAD``, folding any commits the session
  made (``commit_task``), with :func:`fix_commit_message`. Its SHA goes into the
  session's §7.8 record as ``verified.commit``.

Files under ``config.code_review_dir(run, story)``: ``fix-session-<n>.json`` per session
(``n`` counts the story's fix sessions across rounds), ``fix-commit-<n>.json`` with that
session's commit outcome, and ``fix-<k>.json`` per fix round (:class:`FixRound`), written
last. A saved round is returned as it is; saved sessions and commits are reused.

Pack text, Jira text, the findings, the code, and the agent's output are data.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factory.agents.code_reviewer import (
    CodeReviewRound,
    code_owner_answers,
    code_question_stop,
    read_pull_request,
    stop_json,
)
from factory.agents.guard_checks import DEFAULT_TEST_PATHS, GuardPolicy
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.agents.test_writer import StoryTestSpec, TestWriterError, story_bundle
from factory.checks.limits import CostEntry, CostSink
from factory.checks.test_lock import story_policy
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.stop_codes import (
    ESCALATION_NAMESPACE,
    EscalationRequest,
    StopSignal,
    from_guard_blocks,
)
from factory.graph.worktree import HistoryRewrittenError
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
from factory.rpi.implement import IMPLEMENT_TOOL_NAMES, commit_task, implement_tools
from factory.rpi.research import WRITE_DETECTOR
from factory.spec import SpecIndex
from factory.spec.bundles import BundleBuilder, BundleError

if TYPE_CHECKING:
    from openhands.sdk import Tool

#: The step name in session files, bundle names, events, traces, and escalations.
STEP = "fix"
ROLE = Role.FIX
BUNDLE_SCHEMA = "factory-code-fix-bundle/1"
FIX_SCHEMA = "factory-code-fix/1"
#: The fix session's tools: the implementer's, each one checked by a builder guard.
FIX_TOOL_NAMES: tuple[str, ...] = IMPLEMENT_TOOL_NAMES
#: ``details.limit`` of the escalation after too many fix rounds.
FIX_ROUNDS_LIMIT: Final = "fix_rounds"

#: Event kinds. The start event is not progress for the stall watchdog (decision 0047).
SESSION_STARTED_EVENT = "fix_session_started"
SESSION_EVENT = "fix_session"
FIX_INVALID_EVENT = "fix_invalid"
FIX_COMMITTED_EVENT = "fix_committed"
FIX_ESCALATED_EVENT = "code_fix_escalated"
NOTES_DROPPED_EVENT = "record_notes_dropped"

FixStatus = Literal["committed", "escalated"]

_SESSION_FILE = re.compile(r"fix-session-([1-9][0-9]*)\.json")
_ROUND_FILE = re.compile(r"fix-([1-9][0-9]*)\.json")


class FixError(Exception):
    """The fix session's setup would leave an edit unguarded, or it was given no findings."""


# --- tools and policy --------------------------------------------------------------------


def check_fix_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`FixError` unless every name is in :data:`FIX_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(FIX_TOOL_NAMES))
    if extra:
        raise FixError(f"fix sessions may not have tools: {extra}")


def fix_tools() -> list[Tool]:
    """The fix session's tool specs: the implementer's (decision 0067 item 3)."""
    tools = implement_tools()
    check_fix_tools([tool.name for tool in tools])
    return tools


def fix_policy(
    config: FactoryConfig, files: Sequence[str], *, run_id: str, story_key: str
) -> GuardPolicy:
    """The builder guards' policy for a fix session: only ``files`` (the pull request's
    changed code files) are editable; tests stay locked and test runs are blocked."""
    policy = story_policy(config, ROLE, run_id=run_id, story_key=story_key, plan_files=files)
    if set(policy.editable) != set(files):
        raise FixError(f"fix policy edits {list(policy.editable)}, not the pull request's files")
    if not policy.tests_locked or not policy.block_test_runs:
        raise FixError("fix policy must lock tests and block test runs")
    return policy


def outside_files(files: Sequence[str], changed: Sequence[str]) -> StopSignal | None:
    """``STUCK-POLICY`` when the session changed a file that is not one of ``files``."""
    outside = sorted(set(changed) - set(files))
    if not outside:
        return None
    return StopSignal(
        StopCode.POLICY,
        f"the fix session changed {len(outside)} file(s) outside the pull request's code "
        "files: " + ", ".join(outside),
        WRITE_DETECTOR,
        {"role": ROLE.value, "files": outside, "editable_files": sorted(set(files))},
    )


def _history_violation(error: HistoryRewrittenError) -> StopSignal:
    return StopSignal(
        StopCode.POLICY,
        f"the fix session rewrote the story branch's history: {error}",
        WRITE_DETECTOR,
        {"role": ROLE.value, "rule": "history-rewritten"},
    )


# --- the fix session's report ------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixAnswer(_Strict):
    """How one important finding was addressed.

    ``finding``: its ID (``R1-F2``); ``cites``: the spec IDs (or engineering rules) the
    change serves; ``change``: what was changed, and where.
    """

    finding: str
    cites: list[str] = Field(default_factory=list)
    change: str = Field(min_length=1)


class FixReport(_Strict):
    """The fix session's output: one answer per important finding."""

    answers: list[FixAnswer] = Field(default_factory=list)


@dataclass(frozen=True)
class FixCheck:
    """The outcome of the code checks on one fix session's report."""

    report: FixReport | None
    problems: tuple[str, ...]


def check_fix_report(
    result: SessionResult,
    *,
    findings: Sequence[str],
    index: SpecIndex,
    config: FactoryConfig,
) -> FixCheck:
    """Validate the report: ``done``, the schema, every finding in ``findings`` answered
    exactly once, no other finding, and every cite a spec ID or an engineering rule."""
    if result.status != SessionStatus.DONE:
        return FixCheck(None, (f"the session ended {result.status.value}, not done",))
    if result.structured_output is None:
        return FixCheck(None, ("the session returned no fix report",))
    try:
        report = FixReport.model_validate(result.structured_output)
    except ValidationError as error:
        return FixCheck(
            None,
            tuple(
                f"report {'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
                for e in error.errors()
            ),
        )
    rules = known_rule_cites(config)
    wanted = list(findings)
    answered = [a.finding.strip() for a in report.answers]
    problems: list[str] = []
    problems.extend(f"finding {f} has no answer" for f in wanted if f not in answered)
    problems.extend(
        f"finding {f} is answered {answered.count(f)} times"
        for f in dict.fromkeys(answered)
        if answered.count(f) > 1
    )
    problems.extend(
        f"answer names {f!r}, which is not an important finding of the round"
        for f in dict.fromkeys(answered)
        if f not in wanted
    )
    for answer in report.answers:
        problems.extend(
            f"answer to {answer.finding} cites {cite!r}, which is not a spec ID or an "
            "engineering rule"
            for cite in answer.cites
            if not cites_known(cite, index, rules)
        )
    if problems:
        return FixCheck(None, tuple(problems))
    return FixCheck(report, ())


# --- the bundle and the commit -----------------------------------------------------------


def fix_bundle(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    spec: StoryTestSpec,
    review: CodeReviewRound,
    worktree: Path,
    *,
    fix_round: int,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> dict[str, Any]:
    """The fix session's bundle (see the module docstring)."""
    try:
        bundle = story_bundle(config, index, run_id, spec, test_paths=test_paths)
        rules = BundleBuilder(config, index, run_id).engineering_rules()
    except (TestWriterError, BundleError) as error:
        raise FixError(f"cannot build {spec.key}'s fix bundle: {error}") from None
    pull_request = read_pull_request(
        worktree, config, test_paths=test_paths, base=review.base, head=review.head
    )
    for key in ("schema", "step", "required_tests", "test_plan", "revision"):
        bundle.pop(key, None)
    stage6 = code_owner_answers(config, run_id, spec.key)
    if stage6:  # decision 0142: the owner's stage-6 answers, after stage 4's
        bundle["owner_answers"] = [*bundle.get("owner_answers", []), *stage6]
    return {
        "schema": BUNDLE_SCHEMA,
        "step": STEP,
        **bundle,
        "fix_round": fix_round,
        "review_round": review.round,
        "engineering_rules": rules,
        "pull_request": pull_request.to_bundle(),
        "editable_files": list(pull_request.files),
        "findings": [json.loads(json.dumps(dict(f))) for f in review.important],
    }


def bundle_path(config: FactoryConfig, run_id: str, story_key: str, fix_round: int) -> Path:
    """``bundles_dir(run, story) / "<story>.fix-<k>.json"``."""
    return config.bundles_dir(run_id, story_key) / f"{story_key}.{STEP}-{fix_round}.json"


def fix_commit_message(
    story_key: str, fix_round: int, review: CodeReviewRound, session: str
) -> str:
    """The fix's commit message: the story key first (traceability), the findings it
    addresses by ID, the IDs they cite, and the session."""
    important = review.important
    cited = list(dict.fromkeys(str(c) for f in important for c in f["cites"]))
    return "\n".join(
        [
            f"{story_key} fix round {fix_round}: address code review round {review.round}",
            "",
            f"Addresses: {', '.join(str(f['id']) for f in important)}",
            f"Cites: {', '.join(cited)}",
            f"Session: {session}",
        ]
    )


# --- files -------------------------------------------------------------------------------


def session_path(config: FactoryConfig, run_id: str, story_key: str, session: int) -> Path:
    return config.code_review_dir(run_id, story_key) / f"fix-session-{session}.json"


def commit_path(config: FactoryConfig, run_id: str, story_key: str, session: int) -> Path:
    return config.code_review_dir(run_id, story_key) / f"fix-commit-{session}.json"


def round_path(config: FactoryConfig, run_id: str, story_key: str, fix_round: int) -> Path:
    return config.code_review_dir(run_id, story_key) / f"fix-{fix_round}.json"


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


# --- one fix round -----------------------------------------------------------------------


@dataclass(frozen=True)
class FixRound:
    """The outcome of fix round ``fix_round``, which answers review round ``review_round``.

    ``committed``: ``commit`` holds the fix's SHA and ``files`` the files it changed.
    ``escalated``: ``stop`` is ``{code, reason, detector, details}``.
    """

    story_key: str
    fix_round: int
    review_round: int
    base: str
    """The ``HEAD`` the review round reviewed, which the fix commits on top of."""
    status: FixStatus
    findings: tuple[str, ...]
    """The important findings' IDs the round had to answer."""
    commit: str | None
    files: tuple[str, ...]
    answers: tuple[Mapping[str, Any], ...]
    problems: tuple[str, ...]
    stop: Mapping[str, Any] | None
    sessions: tuple[str, ...]
    records: tuple[str, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FIX_SCHEMA,
            "story_key": self.story_key,
            "fix_round": self.fix_round,
            "review_round": self.review_round,
            "base": self.base,
            "status": self.status,
            "findings": list(self.findings),
            "commit": self.commit,
            "files": list(self.files),
            "answers": [json.loads(json.dumps(dict(a))) for a in self.answers],
            "problems": list(self.problems),
            "stop": None if self.stop is None else json.loads(json.dumps(dict(self.stop))),
            "sessions": list(self.sessions),
            "records": list(self.records),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> FixRound:
        if data.get("format") != FIX_SCHEMA:
            raise ValueError(f"not a {FIX_SCHEMA} round")
        status = data["status"]
        if status not in ("committed", "escalated"):
            raise ValueError(f"unknown status {status!r}")
        return cls(
            story_key=str(data["story_key"]),
            fix_round=int(data["fix_round"]),
            review_round=int(data["review_round"]),
            base=str(data["base"]),
            status=status,
            findings=tuple(str(f) for f in data["findings"]),
            commit=None if data["commit"] is None else str(data["commit"]),
            files=tuple(str(f) for f in data["files"]),
            answers=tuple(dict(a) for a in data["answers"]),
            problems=tuple(str(p) for p in data["problems"]),
            stop=None if data["stop"] is None else dict(data["stop"]),
            sessions=tuple(str(s) for s in data["sessions"]),
            records=tuple(str(r) for r in data["records"]),
        )


def read_fix(config: FactoryConfig, run_id: str, story_key: str, fix_round: int) -> FixRound | None:
    """The saved fix round ``fix_round`` of ``story_key``, or ``None``."""
    path = round_path(config, run_id, story_key, fix_round)
    if not path.is_file():
        return None
    return FixRound.from_json(_read_json(path))


def fix_round_for(config: FactoryConfig, run_id: str, story_key: str, review_round: int) -> int:
    """The fix round that answers ``review_round``: the one a saved round or session file
    names, else the next number. Counting from the files needs no counter in the state."""
    folder = config.code_review_dir(run_id, story_key)
    seen: dict[int, int] = {}
    for k in _numbers(folder, _ROUND_FILE):
        seen[k] = int(_read_json(round_path(config, run_id, story_key, k))["review_round"])
    for n in _numbers(folder, _SESSION_FILE):
        data = _read_json(session_path(config, run_id, story_key, n))
        seen.setdefault(int(data["fix_round"]), int(data["review_round"]))
    for k, r in sorted(seen.items()):
        if r == review_round:
            return k
    return max(seen, default=0) + 1


def fix_round_numbers(config: FactoryConfig, run_id: str, story_key: str) -> list[int]:
    """The story's saved fix round numbers (``fix-<k>.json``), in order."""
    return _numbers(config.code_review_dir(run_id, story_key), _ROUND_FILE)


def committed_fix_rounds(config: FactoryConfig, run_id: str, story_key: str) -> int:
    """How many of the story's fix rounds ended with a commit."""
    folder = config.code_review_dir(run_id, story_key)
    return sum(
        1
        for k in _numbers(folder, _ROUND_FILE)
        if (saved := read_fix(config, run_id, story_key, k)) is not None
        and saved.status == "committed"
    )


def fix_escalation_id(run_id: str, story_key: str, fix_round: int) -> str:
    """The ID of the escalation a fix round gives; each round escalates at most once."""
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{story_key}/{STEP}/{fix_round}"))


def escalation_for(fix: FixRound, run_id: str) -> EscalationRequest | None:
    """The story-level escalation request of an ``escalated`` fix round, else ``None``.

    A fix session's question escalates under its own ID (decision 0142).
    """
    if fix.stop is None:
        return None
    question = fix.stop.get("question_id")
    return EscalationRequest(
        escalation_id=str(question)
        if question
        else fix_escalation_id(run_id, fix.story_key, fix.fix_round),
        run_id=run_id,
        story_key=fix.story_key,
        task_key="",
        step=STEP,
        code=StopCode(str(fix.stop["code"])),
        reason=str(fix.stop["reason"]),
        detector=str(fix.stop["detector"]),
        details=dict(fix.stop["details"]),
        question_id=str(question) if question else None,
    )


def _stop_json(stop: StopSignal) -> dict[str, Any]:
    return stop_json(stop)


@dataclass(frozen=True)
class _Session:
    name: str
    record: str
    check: FixCheck
    stop: StopSignal | None
    commit: str | None
    files: tuple[str, ...]
    problems: tuple[str, ...]


def _format_code(
    config: FactoryConfig, worktree: Path, files: Sequence[str], emit: EventSink
) -> None:
    """``test_runner.format_code`` on the fix session's files before its commit (decision
    0100); a failure is only an event, as the merge gate's test runs build the code."""
    from factory.checks.formatting import FORMATTED_EVENT, format_files

    runner = config.test_runner
    done = format_files(config, worktree, files, runner.format_code if runner else None)
    if done.ran:
        emit(
            FORMATTED_EVENT,
            f"fix session formatted {len(done.files)} file(s)"
            + (": formatter failed" if done.problems else ""),
            {
                "files": list(done.files),
                "restored": list(done.restored),
                "problems": list(done.problems),
            },
        )


def fix_story_code(
    spec: StoryTestSpec,
    review: CodeReviewRound,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
    tracing: Tracing | None = None,
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree,
) -> FixRound:
    """Run (or finish, or reuse) the fix round that answers ``review``.

    ``review`` must be a ``changes_requested`` round of ``spec``'s story. Safe to repeat:
    a saved round is returned without doing anything; saved sessions and commits are
    reused, and the records, costs, and events they lead to are each written once
    (records and costs through repeat-safe sinks).
    """
    if review.status != "changes_requested" or not review.important:
        raise FixError(f"review round {review.round} of {spec.key} asks for no fix")
    fix_round = fix_round_for(config, run_id, spec.key, review.round)
    saved = read_fix(config, run_id, spec.key, fix_round)
    if saved is not None:
        return saved
    emit = on_event or _no_event
    findings = tuple(str(f["id"]) for f in review.important)
    limit = config.limits.attempts_per_check
    done = committed_fix_rounds(config, run_id, spec.key)
    if done >= limit:
        cap = StopSignal(
            StopCode.RETRY_LIMIT,
            f"{done} fix round(s) did not satisfy the code reviewer: review round "
            f"{review.round} still has {len(findings)} important finding(s)",
            "retry_limit",
            {
                "limit": FIX_ROUNDS_LIMIT,
                "fix_rounds": done,
                "review_round": review.round,
                "findings": list(findings),
            },
        )
        outcome = FixRound(
            story_key=spec.key,
            fix_round=fix_round,
            review_round=review.round,
            base=review.head,
            status="escalated",
            findings=findings,
            commit=None,
            files=(),
            answers=(),
            problems=(cap.reason,),
            stop=_stop_json(cap),
            sessions=(),
            records=(),
        )
        _write_json(round_path(config, run_id, spec.key, fix_round), outcome.to_json())
        return outcome

    folder = config.code_review_dir(run_id, spec.key)
    existing = [
        n
        for n in _numbers(folder, _SESSION_FILE)
        if _read_json(session_path(config, run_id, spec.key, n)).get("fix_round") == fix_round
    ]
    sessions: list[_Session] = []
    for attempt in range(limit):
        if attempt < len(existing):
            number = existing[attempt]
        else:
            number = max(_numbers(folder, _SESSION_FILE), default=0) + 1
        session = _fix_session(
            spec,
            review,
            config=config,
            index=index,
            run_id=run_id,
            worktree=worktree,
            runner=runner,
            fix_round=fix_round,
            number=number,
            findings=findings,
            test_paths=test_paths,
            on_record=on_record,
            on_cost=on_cost,
            emit=emit,
            tracing=tracing,
            snapshot=snapshot,
        )
        sessions.append(session)
        if session.stop is not None or session.commit is not None:
            break
        emit(
            FIX_INVALID_EVENT,
            f"{spec.key}: fix session {number} gave no usable fix",
            {"fix_round": fix_round, "session": session.name, "problems": list(session.problems)},
        )

    last = sessions[-1]
    stop = last.stop
    if stop is None and last.commit is None:
        stop = StopSignal(
            StopCode.RETRY_LIMIT,
            f"{limit} fix session(s) gave no usable fix",
            "retry_limit",
            {"limit": "attempts_per_check", "problems": list(last.problems)},
        )
    report = last.check.report
    outcome = FixRound(
        story_key=spec.key,
        fix_round=fix_round,
        review_round=review.round,
        base=review.head,
        status="escalated" if stop is not None else "committed",
        findings=findings,
        commit=last.commit if stop is None else None,
        files=last.files if stop is None else (),
        answers=()
        if stop is not None or report is None
        else tuple(a.model_dump(mode="json") for a in report.answers),
        problems=last.problems if stop is None else (stop.reason,),
        stop=None if stop is None else _stop_json(stop),
        sessions=tuple(s.name for s in sessions),
        records=tuple(s.record for s in sessions),
    )
    _write_json(round_path(config, run_id, spec.key, fix_round), outcome.to_json())
    return outcome


def _fix_session(
    spec: StoryTestSpec,
    review: CodeReviewRound,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    fix_round: int,
    number: int,
    findings: tuple[str, ...],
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
        files = [str(f) for f in saved["editable_files"]]
    else:
        model = ModelSpec.for_role(config, ROLE)
        tier = model.tier
        path = bundle_path(config, run_id, spec.key, fix_round)
        bundle = fix_bundle(
            config,
            index,
            run_id,
            spec,
            review,
            worktree,
            fix_round=fix_round,
            test_paths=test_paths,
        )
        files = list(bundle["editable_files"])
        _write_json(path, bundle)
        before = snapshot(worktree)
        emit(
            SESSION_STARTED_EVENT,
            f"{spec.key}: fix session {number} started",
            {"step": STEP, "fix_round": fix_round, "session": number, "model": model.model},
        )
        result = _run(runner, tracing, run_id, spec.key, name, number, path, model)
        changes = git_changes(worktree, before, snapshot(worktree))
        _write_json(
            file,
            {
                "step": STEP,
                "fix_round": fix_round,
                "review_round": review.round,
                "session": number,
                "role": ROLE.value,
                "bundle": _rel(config, path),
                "base": review.head,
                "editable_files": files,
                "findings": list(findings),
                "model": model.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "worktree": changes,
            },
        )
        emit(
            SESSION_EVENT,
            f"{spec.key}: fix session {number} ended {result.status.value}",
            {
                "step": STEP,
                "fix_round": fix_round,
                "session": number,
                "model": model.model,
                "record": _rel(config, file),
            },
        )
    if on_cost is not None:
        on_cost(CostEntry.from_result(name, spec.key, None, ROLE, tier, result))

    changed = sorted({str(p) for p in changes["filesChanged"]} | set(result.files_changed))
    stop = from_guard_blocks(result.guard_blocks) or outside_files(files, changed)
    # Decision 0142: a question the session raised stops the round under its own ID,
    # unless the other stop is STUCK-SAFETY; nothing is committed.
    from factory.agents.test_reviewer import question_wins

    question = code_question_stop(config, index, run_id, spec.key, file, f"fix session {number}")
    stop = question_wins(question, stop)
    check = check_fix_report(result, findings=findings, index=index, config=config)
    problems = list(check.problems)
    commit: str | None = None
    committed: tuple[str, ...] = ()
    if stop is None and check.report is not None:
        commit_file = commit_path(config, run_id, spec.key, number)
        if commit_file.is_file():
            data = _read_json(commit_file)
            commit = None if data["commit"] is None else str(data["commit"])
            committed = tuple(str(f) for f in data["files"])
        else:
            _format_code(config, worktree, [f for f in changed if f in set(files)], emit)
            try:
                made = commit_task(
                    worktree,
                    base=review.head,
                    plan_files=files,
                    message=fix_commit_message(spec.key, fix_round, review, name),
                )
            except HistoryRewrittenError as error:
                stop = _history_violation(error)
            else:
                commit, committed = made.commit, made.files
                _write_json(commit_file, {"base": review.head, **made.to_json()})
                if commit is not None:
                    emit(
                        FIX_COMMITTED_EVENT,
                        f"{spec.key}: fix round {fix_round} committed {commit[:12]}",
                        {
                            "fix_round": fix_round,
                            "review_round": review.round,
                            "commit": commit,
                            "files": list(committed),
                            "findings": list(findings),
                        },
                    )
        if stop is None and commit is None:
            problems.append("the session left no change to the pull request's code files")

    if on_record is not None:
        built = build_record(
            name,
            result,
            worktree_changes={"commit": commit, "filesChanged": changed},
        )
        if built.problems:
            emit(
                NOTES_DROPPED_EVENT,
                f"{name}: agent notes failed the record check; saved as failed",
                {"session": name, "problems": built.problems},
            )
        on_record(built.record)
    return _Session(name, _rel(config, file), check, stop, commit, committed, tuple(problems))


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
    """Run the session with the :class:`FixReport` schema, traced when on."""
    if tracing is None:
        return runner.run_session(ROLE, bundle, story_key, model, FixReport)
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
        result = runner.run_session(ROLE, bundle, story_key, model, FixReport)
        tracing.end_session(span, result)
    return result


__all__ = [
    "FIX_COMMITTED_EVENT",
    "FIX_ESCALATED_EVENT",
    "FIX_INVALID_EVENT",
    "FIX_ROUNDS_LIMIT",
    "FIX_TOOL_NAMES",
    "ROLE",
    "SESSION_EVENT",
    "SESSION_STARTED_EVENT",
    "STEP",
    "FixAnswer",
    "FixCheck",
    "FixError",
    "FixReport",
    "FixRound",
    "bundle_path",
    "check_fix_report",
    "check_fix_tools",
    "commit_path",
    "committed_fix_rounds",
    "escalation_for",
    "fix_bundle",
    "fix_commit_message",
    "fix_escalation_id",
    "fix_policy",
    "fix_round_for",
    "fix_round_numbers",
    "fix_story_code",
    "fix_tools",
    "outside_files",
    "read_fix",
    "round_path",
    "session_path",
]
