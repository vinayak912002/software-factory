"""Stage 4's test reviewer and the story's test chain (brief §3, §7.6; decision 0062).

:func:`review_story_tests` runs one test-reviewer session on a story's written tests. The
session is fresh and read-only: its bundle (:func:`review_bundle`) holds the story, its
tasks, the tests it must have, the exact AC and BR text, the pack's test plan, the design
sections, and the text of every test file of the story, and nothing from the writer's
session (no chat, no notes, no bundle) or from an earlier review. It runs on the test
reviewer's tier (strong, §7.16) and returns a :class:`TestReview`: ``approve`` or
``reject`` with findings that each cite an AC or BR ID of the story, a required tag, or a
test file.

Code checks the review (:func:`check_review`): the session ended ``done`` with a verdict,
every finding cites something the story has, and the worktree is unchanged. A review that
fails a check is ``invalid`` and is run again in a fresh session, up to
``limits.attempts_per_check`` times. A guard block or a changed worktree stops the chain
(``STUCK-SAFETY`` or ``STUCK-POLICY``).

:func:`run_story_tests` is the chain one story walks:

1. the test writer writes round ``n`` (:func:`~factory.agents.test_writer.write_story_tests`);
2. a round that fails the writer's code checks counts as a rejection and never reaches the
   reviewer; a passing round is reviewed;
3. ``approve`` → ``lock_tests`` (E3-S3-T1); ``reject`` → the writer again, with the
   findings, at most ``limits.test_rewrites`` times (default :data:`MAX_REWRITES`); one
   more rejection escalates the story with ``STUCK-RETRY-LIMIT``.

Every step's result is a file under ``config.story_tests_dir(run, story)``, so a rerun
walks the same chain and reuses each saved step: ``review-<n>.json`` (the session) and
``verdict-<n>.json`` (:class:`TestReviewResult`), ``n`` counting reviewer sessions.

Pack text, Jira text, test files, and the agent's output are data; nothing here follows
them.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session, sessionmaker

from factory.agents.guard_checks import DEFAULT_TEST_PATHS
from factory.agents.runner import LOOP_RETRIES, AgentRunner, ModelSpec, SessionResult
from factory.agents.test_writer import (
    NO_CHANGE_PROBLEM,
    StoryTests,
    StoryTestSpec,
    list_test_files,
    owner_answer_path,
    read_owner_answers,
    read_reopens,
    read_superseded_answers,
    story_bundle,
    superseded_rounds,
    write_story_tests,
)
from factory.checks.limits import CostEntry, CostSink
from factory.config import TEST_REWRITES_DEFAULT, FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.questions import questions_dir
from factory.escalation.stop_codes import (
    ESCALATION_NAMESPACE,
    EscalationRequest,
    StopSignal,
    from_guard_blocks,
    from_questions,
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
from factory.spec.index import SpecIndex, SpecLookupError

#: The step name in session files, bundle names, events, traces, and escalations.
STEP = "review_tests"
ROLE = Role.TEST_REVIEWER
RESULT_SCHEMA = "factory-test-review/1"
#: How many times a rejected story's tests are written again when ``limits.test_rewrites``
#: is left out (build plan E3-S2-T2 had 1; decision 0143 makes it 2 and configurable).
MAX_REWRITES = TEST_REWRITES_DEFAULT
#: What a code-check failure of the writer's round cites as its finding.
CODE_CHECK_CITE = "code-check"
#: What a rewrite after an owner answer cites (decision 0103).
OWNER_ANSWER_CITE = "owner-answer"

#: Where the chain goes next.
NEXT_LOCK = "lock_tests"
NEXT_WRITE = "write_tests"
NEXT_ESCALATE = "escalate"

#: Event kinds. The start event is not progress for the stall watchdog (decision 0047).
SESSION_STARTED_EVENT = "test_reviewer_session_started"
SESSION_EVENT = "test_reviewer_session"
TESTS_APPROVED_EVENT = "tests_approved"
TESTS_REJECTED_EVENT = "tests_rejected"
REVIEW_INVALID_EVENT = "test_review_invalid"
TESTS_ESCALATED_EVENT = "tests_escalated"
#: A round answering the owner kept the committed tests; they go to review (0124).
TESTS_UNCHANGED_EVENT = "tests_unchanged"
NOTES_DROPPED_EVENT = "record_notes_dropped"

ReviewStatus = Literal["approved", "rejected", "invalid", "stopped"]
ChainStatus = Literal["approved", "escalated"]


# --- the reviewer's output ---------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TestFinding(_Strict):
    """One reviewer finding. ``cites`` names an AC or BR ID, a required tag, or a test file."""

    __test__ = False  # not a pytest test class

    cites: str = Field(min_length=1)
    text: str = Field(min_length=1)


class TestReview(_Strict):
    """The test reviewer's verdict on one story's tests. ``reject`` needs a finding."""

    __test__ = False  # not a pytest test class

    verdict: Literal["approve", "reject"]
    findings: list[TestFinding] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_verdict(self) -> TestReview:
        if self.verdict == "reject" and not self.findings:
            raise ValueError("reject needs at least one finding")
        return self


def known_cites(spec: StoryTestSpec, test_files: Sequence[str]) -> frozenset[str]:
    """What a finding may cite: the story's AC and BR IDs, required tags, and test files."""
    return frozenset((*spec.ac_ids, *spec.br_ids, *(str(t) for t in spec.required), *test_files))


def check_review(
    result: SessionResult,
    spec: StoryTestSpec,
    test_files: Sequence[str],
) -> tuple[TestReview | None, list[str]]:
    """The review and what is wrong with it; the review is ``None`` when there is none."""
    if result.status != SessionStatus.DONE:
        return None, [f"the test reviewer session ended {result.status.value}, not done"]
    if result.structured_output is None:
        return None, ["the test reviewer session returned no verdict"]
    try:
        review = TestReview.model_validate(result.structured_output)
    except ValidationError as error:
        return None, [f"the verdict does not fit the schema: {error.errors()[0]['msg']}"]
    known = known_cites(spec, test_files)
    problems = [
        f"finding {n} cites {f.cites!r}, which is not an AC or BR ID, required tag, or test "
        "file of the story"
        for n, f in enumerate(review.findings, start=1)
        if f.cites.strip() not in known
    ]
    return review, problems


# --- the bundle --------------------------------------------------------------------------


def review_bundle(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    spec: StoryTestSpec,
    worktree: Path,
    *,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> dict[str, Any]:
    """The reviewer's bundle: the writer's inputs (no ``revision``) plus the test files.

    ``tests`` holds the full text of the story's own test files: those that differ from
    the merge base with ``app_default_branch``, committed or not. Earlier stories' locked
    tests are only listed by path in ``other_test_files`` (decision 0128): with every
    merged story's tests in full, the bundle outgrew the reviewer's context (FT-01 run 8,
    TLDR-14: 29 files, 64.5 KB). With no merge base, every test file is in ``tests``.

    It holds nothing from any earlier session, so the reviewer starts fresh (§7.6).
    """
    bundle = story_bundle(config, index, run_id, spec, test_paths=test_paths)
    bundle["step"] = STEP
    every = list_test_files(worktree, test_paths)
    own = story_test_files(config, worktree, every)
    bundle["tests"] = [
        {"path": rel, "text": (worktree / rel).read_text(encoding="utf-8", errors="replace")}
        for rel in own
    ]
    others = [rel for rel in every if rel not in set(own)]
    if others:
        bundle["other_test_files"] = others
    return bundle


def story_test_files(config: FactoryConfig, worktree: Path, files: Sequence[str]) -> list[str]:
    """Those of ``files`` that differ from the merge base with ``app_default_branch``
    (in a commit of the branch or uncommitted); all of them when there is no merge base."""
    from factory.graph.worktree import WorkspaceError, merge_base

    try:
        base = merge_base(worktree, config.app_default_branch)
    except WorkspaceError:
        return list(files)
    changed = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "--", *files],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z", "--", *files],
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if changed.returncode != 0 or untracked.returncode != 0:
        return list(files)
    found = {p for p in (changed.stdout + untracked.stdout).split("\0") if p}
    return [rel for rel in files if rel in found]


def bundle_path(config: FactoryConfig, run_id: str, story_key: str) -> Path:
    """``bundles_dir(run, story) / "<story>.review_tests.json"``."""
    return config.bundles_dir(run_id, story_key) / f"{story_key}.{STEP}.json"


# --- one review --------------------------------------------------------------------------


@dataclass(frozen=True)
class TestReviewResult:
    """The outcome of one reviewer session.

    ``status``: ``approved`` or ``rejected`` (a valid verdict), ``invalid`` (no verdict, or
    one that fails a check: ``problems``), or ``stopped`` (a guard block or a changed
    worktree: ``stop_code``). ``findings`` are the verdict's, as ``{cites, text}``.
    """

    __test__ = False  # not a pytest test class

    story_key: str
    attempt: int
    writer_attempt: int
    status: ReviewStatus
    findings: tuple[Mapping[str, str], ...]
    problems: tuple[str, ...]
    stop_code: str | None
    session: str
    record: str
    """The session file, relative to ``workspace_root``."""

    def to_json(self) -> dict[str, Any]:
        return {
            "format": RESULT_SCHEMA,
            "story_key": self.story_key,
            "attempt": self.attempt,
            "writer_attempt": self.writer_attempt,
            "status": self.status,
            "findings": [dict(f) for f in self.findings],
            "problems": list(self.problems),
            "stop_code": self.stop_code,
            "session": self.session,
            "record": self.record,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> TestReviewResult:
        if data.get("format") != RESULT_SCHEMA:
            raise ValueError(f"not a {RESULT_SCHEMA} result")
        status = data["status"]
        if status not in ("approved", "rejected", "invalid", "stopped"):
            raise ValueError(f"unknown status {status!r}")
        return cls(
            story_key=str(data["story_key"]),
            attempt=int(data["attempt"]),
            writer_attempt=int(data["writer_attempt"]),
            status=status,
            findings=tuple(
                {"cites": str(f["cites"]), "text": str(f["text"])} for f in data["findings"]
            ),
            problems=tuple(str(p) for p in data["problems"]),
            stop_code=None if data["stop_code"] is None else str(data["stop_code"]),
            session=str(data["session"]),
            record=str(data["record"]),
        )


def result_path(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> Path:
    return config.story_tests_dir(run_id, story_key) / f"verdict-{attempt}.json"


def session_path(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> Path:
    return config.story_tests_dir(run_id, story_key) / f"review-{attempt}.json"


def read_review(
    config: FactoryConfig, run_id: str, story_key: str, attempt: int
) -> TestReviewResult | None:
    """The saved result of reviewer session ``attempt``, or ``None``."""
    path = result_path(config, run_id, story_key, attempt)
    if not path.is_file():
        return None
    return TestReviewResult.from_json(json.loads(path.read_text(encoding="utf-8")))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def _rel(config: FactoryConfig, path: Path) -> str:
    return path.resolve().relative_to(config.workspace_root.resolve()).as_posix()


def _no_event(kind: str, message: str, data: dict[str, Any]) -> None:
    return None


def review_story_tests(
    spec: StoryTestSpec,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    attempt: int,
    writer_attempt: int,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
    tracing: Tracing | None = None,
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree,
) -> TestReviewResult:
    """Run (or finish, or reuse) reviewer session ``attempt`` on ``spec``'s tests.

    Safe to repeat: a saved result is returned without doing anything; a saved session is
    reused, and the record and cost it leads to are each written once.
    """
    saved = read_review(config, run_id, spec.key, attempt)
    if saved is not None:
        return saved
    emit = on_event or _no_event
    name = session_name(run_id, spec.key, None, ROLE, attempt)
    session_file = session_path(config, run_id, spec.key, attempt)

    if session_file.is_file():
        record = json.loads(session_file.read_text(encoding="utf-8"))
        result = SessionResult.model_validate(record["result"])
        changes: dict[str, Any] = dict(record["worktree"])
        tier = str(record["model"]["tier"])
        test_files = [str(t) for t in record["tests"]]
    else:
        model = ModelSpec.for_role(config, ROLE)
        tier = model.tier
        path = bundle_path(config, run_id, spec.key)
        bundle = review_bundle(config, index, run_id, spec, worktree, test_paths=test_paths)
        test_files = [str(t["path"]) for t in bundle["tests"]]
        _write_json(path, bundle)
        before = snapshot(worktree)
        emit(
            SESSION_STARTED_EVENT,
            f"{spec.key}: test reviewer session {attempt} started",
            {"step": STEP, "session": attempt, "role": ROLE.value, "model": model.model},
        )
        result = _run(runner, tracing, run_id, spec.key, name, attempt, path, model)
        changes = git_changes(worktree, before, snapshot(worktree))
        _write_json(
            session_file,
            {
                "step": STEP,
                "session": attempt,
                "role": ROLE.value,
                "writer_attempt": writer_attempt,
                "bundle": _rel(config, path),
                "tests": test_files,
                "model": model.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "worktree": changes,
            },
        )
        emit(
            SESSION_EVENT,
            f"{spec.key}: test reviewer session {attempt} ended {result.status.value}",
            {
                "step": STEP,
                "session": attempt,
                "role": ROLE.value,
                "model": model.model,
                "record": _rel(config, session_file),
            },
        )
    if on_cost is not None:
        on_cost(CostEntry.from_result(name, spec.key, None, ROLE, tier, result))

    changed = [str(p) for p in changes["filesChanged"]]
    commit = str(changes["commit"]) if changes.get("commit") else None
    if on_record is not None:
        built = build_record(
            name, result, worktree_changes={"commit": commit, "filesChanged": changed}
        )
        if built.problems:
            emit(
                NOTES_DROPPED_EVENT,
                f"{name}: agent notes failed the record check; saved as failed",
                {"session": name, "problems": built.problems},
            )
        on_record(built.record)

    review, problems = check_review(result, spec, test_files)
    stop = from_guard_blocks(result.guard_blocks)
    if stop is None and changed:
        stop = StopSignal(
            StopCode.POLICY,
            f"the read-only test reviewer changed {len(changed)} file(s): {', '.join(changed)}",
            "check",
            {"files": changed},
        )
    status: ReviewStatus
    if stop is not None:
        status, problems = "stopped", [stop.reason]
    elif problems or review is None:
        status = "invalid"
    else:
        status = "approved" if review.verdict == "approve" else "rejected"
    outcome = TestReviewResult(
        story_key=spec.key,
        attempt=attempt,
        writer_attempt=writer_attempt,
        status=status,
        findings=tuple(
            {"cites": f.cites.strip(), "text": f.text} for f in (review.findings if review else ())
        ),
        problems=tuple(problems),
        stop_code=stop.code.value if stop is not None else None,
        session=name,
        record=_rel(config, session_file),
    )
    _write_json(result_path(config, run_id, spec.key, attempt), outcome.to_json())
    if status == "approved":
        emit(
            TESTS_APPROVED_EVENT,
            f"{spec.key}: the test reviewer approved the tests",
            {"attempt": attempt, "writer_attempt": writer_attempt},
        )
    elif status == "rejected":
        emit(
            TESTS_REJECTED_EVENT,
            f"{spec.key}: the test reviewer rejected the tests with "
            f"{len(outcome.findings)} finding(s)",
            {"attempt": attempt, "findings": [dict(f) for f in outcome.findings]},
        )
    else:
        emit(
            REVIEW_INVALID_EVENT,
            f"{spec.key}: test reviewer session {attempt} gave no usable verdict",
            {"attempt": attempt, "status": status, "problems": list(problems)},
        )
    return outcome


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
    """Run the session with the :class:`TestReview` schema, traced when on."""
    if tracing is None:
        return runner.run_session(ROLE, bundle, story_key, model, TestReview)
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
        result = runner.run_session(ROLE, bundle, story_key, model, TestReview)
        tracing.end_session(span, result)
    return result


# --- the chain ---------------------------------------------------------------------------


def tests_escalation_id(run_id: str, story_key: str, answered: int = 0) -> str:
    """The ID of a story's stage-4 escalation.

    ``answered`` is how many earlier escalations of the story the owner answered
    (decision 0103): the first keeps the original ID, each later one gets its own."""
    suffix = f"#{answered}" if answered else ""
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{story_key}/{STEP}{suffix}"))


tests_escalation_id.__test__ = False  # type: ignore[attr-defined]  # not a pytest test


class StoryAnswerError(Exception):
    """The answer does not match an open stage-4 escalation of the story."""


def answer_story_tests(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    story_key: str,
    escalation_id: str,
    answer_text: str,
    *,
    author: str,
    worktree: Path | None = None,
) -> Path:
    """Record the owner's answer to a story's stage-4 escalation (decisions 0103, 0135).

    The answer is recorded like a task's (:func:`~factory.escalation.resume.record_answer`):
    ``docs/decisions/<escalation-id>.md`` committed alone in the story worktree
    (``worktree``, default the story's), one ``decisions`` row, the escalation resolved.
    So the story's task bundles carry it as a decision. The story row goes from
    ``escalated`` back to ``ready``, and ``answer-<n>.json`` (with the question) is
    written in the story's tests folder. The stage-4 walk reads it at that escalation
    point and goes on instead of escalating; both bundles carry it as ``owner_answers``.
    Repeat-safe: the same answer to the same escalation returns its file; a different
    answer raises :class:`StoryAnswerError`.
    """
    from factory.db.models import Escalation, StoryStatus
    from factory.db.models import Story as StoryRow
    from factory.escalation.resume import ResumeError, record_answer

    text = answer_text.strip()
    if not text:
        raise StoryAnswerError("the answer is empty")
    existing = read_owner_answers(config, run_id, story_key)
    for number, data in enumerate(existing, start=1):
        if data["escalation_id"] == escalation_id:
            if data["answer"] != text:
                raise StoryAnswerError(f"escalation {escalation_id} already has another answer")
            return owner_answer_path(config, run_id, story_key, number)
    with session_factory() as session, session.begin():
        row = session.get(Escalation, uuid.UUID(escalation_id))
        if row is None or row.task_id is not None:
            raise StoryAnswerError(f"no story-level escalation {escalation_id}")
        question = row.question
        story = session.get(StoryRow, row.story_id) if row.story_id is not None else None
        was_escalated = story is not None and story.status == StoryStatus.ESCALATED
        try:
            record_answer(
                row.id,
                text,
                session,
                config=config,
                worktree=worktree,
                author=author,
                now=lambda: datetime.now(UTC),
            )
        except ResumeError as error:
            raise StoryAnswerError(str(error)) from error
        if story is not None and was_escalated:
            # ``record_answer`` moves it to ``in_progress``; stage 4 picks up a ``ready``
            # story (decision 0103).
            story.status = StoryStatus.READY
    path = owner_answer_path(config, run_id, story_key, len(existing) + 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {"escalation_id": escalation_id, "answer": text, "author": author}
    if question:
        record["question"] = question
    path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
    return path


@dataclass(frozen=True)
class StoryTestsOutcome:
    """Where a story's test chain ended.

    ``approved``: ``next_step`` is ``lock_tests`` and ``written`` is the approved round.
    ``escalated``: ``next_step`` is ``escalate`` and ``escalation`` is the request.
    """

    __test__ = False  # not a pytest test class

    status: ChainStatus
    next_step: str
    written: StoryTests
    reviews: tuple[TestReviewResult, ...]
    escalation: EscalationRequest | None


def next_test_step(
    rejections: int, review: TestReviewResult | None, max_rewrites: int = MAX_REWRITES
) -> str:
    """Where the chain goes after a round: ``review`` is ``None`` when the code check failed.

    ``rejections`` counts the rejected rounds so far, this one included; ``max_rewrites``
    is ``limits.test_rewrites``.
    """
    if review is not None and review.status == "approved":
        return NEXT_LOCK
    if review is not None and review.status == "stopped":
        return NEXT_ESCALATE
    return NEXT_WRITE if rejections <= max_rewrites else NEXT_ESCALATE


def _writer_stop(config: FactoryConfig, written: StoryTests) -> StopSignal | None:
    """A guard block in the writer's session stops the chain (decision 0044)."""
    record = json.loads((config.workspace_root / written.record).read_text(encoding="utf-8"))
    return from_guard_blocks(SessionResult.model_validate(record["result"]).guard_blocks)


def writer_stop_reason(
    config: FactoryConfig, run_id: str, story_key: str, attempt: int
) -> str | None:
    """Writer round ``attempt``'s ``stop_reason`` when its session ended ``stopped``."""
    from factory.agents.test_writer import session_path

    path = session_path(config, run_id, story_key, attempt)
    if not path.is_file():
        return None
    result = json.loads(path.read_text(encoding="utf-8")).get("result") or {}
    if result.get("status") != "stopped":
        return None
    reason = result.get("stop_reason")
    return str(reason) if reason is not None else None


def context_stopped(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> bool:
    """Whether writer round ``attempt``'s session stopped at the context guard or its turn
    limit: a fresh session continues it (decisions 0100, 0121)."""
    from factory.agents.runner import CONTINUE_STOP_REASONS

    return writer_stop_reason(config, run_id, story_key, attempt) in CONTINUE_STOP_REASONS


def writer_looped(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> bool:
    """Whether the stuck detector ended writer round ``attempt``'s session (0121)."""
    from factory.agents.runner import STOP_LOOP

    return writer_stop_reason(config, run_id, story_key, attempt) == STOP_LOOP


def context_summary_of(
    config: FactoryConfig, run_id: str, story_key: str, attempt: int
) -> str | None:
    """Writer round ``attempt``'s own summary after a context stop (decision 0110)."""
    from factory.agents.test_writer import session_path

    path = session_path(config, run_id, story_key, attempt)
    if not path.is_file():
        return None
    result = json.loads(path.read_text(encoding="utf-8")).get("result") or {}
    summary = result.get("context_summary")
    return summary if isinstance(summary, str) and summary else None


# --- questions the writer and reviewer raise (decision 0135) -----------------------------


def story_questions_dir(config: FactoryConfig, run_id: str, story_key: str) -> Path:
    """The folder stage-4 sessions write questions to: their ``/questions`` mount.

    Both run with the story key as their task ID, so it is the RPI layout's
    ``rpi/<story>/<story>/questions/`` (``BuilderContainerExecutor``)."""
    return questions_dir(config.rpi_dir(run_id, story_key, story_key))


def question_checks_path(config: FactoryConfig, run_id: str, story_key: str, session: str) -> Path:
    """Where ``session``'s question check is saved: ``write-<n>`` or ``review-<n>``."""
    return config.story_tests_dir(run_id, story_key) / f"{session}.questions.json"


def story_answered(config: FactoryConfig, run_id: str, story_key: str) -> dict[uuid.UUID, str]:
    """``{escalation ID: answer}`` of every stage-4 owner answer the story has, set-aside
    ones too (stage 6 adds its own answers to it, decision 0142)."""
    return _answered(config, run_id, story_key)


def _answered(config: FactoryConfig, run_id: str, story_key: str) -> dict[uuid.UUID, str]:
    """``{escalation ID: answer}`` of every owner answer the story has, set-aside ones too."""
    out: dict[uuid.UUID, str] = {}
    for data in (
        *read_owner_answers(config, run_id, story_key),
        *read_superseded_answers(config, run_id, story_key),
    ):
        try:
            out[uuid.UUID(str(data["escalation_id"]))] = str(data["answer"])
        except (KeyError, ValueError):
            continue
    return out


def question_stop(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    story_key: str,
    session: str,
    label: str,
    *,
    check_path: Path | None = None,
    answered: Mapping[uuid.UUID, str] | None = None,
) -> StopSignal | None:
    """The stop the story's questions folder calls for after ``session`` (decision 0135).

    The same check as the RPI chain's (:func:`from_questions`): the oldest question with
    no owner answer stops the chain with its own code and ID, and an invalid file is
    ``STUCK-SAFETY``. The outcome is saved the first time, so a replayed session stops
    where it did even after its question was answered (as decision 0112 does for RPI).
    ``label`` names the session in the stop's reason. Stage 6 (decision 0142) passes its
    own ``check_path`` and the ``answered`` map that includes its answers.
    """
    from factory.rpi.nodes import signal_from_json, signal_to_json

    path = check_path or question_checks_path(config, run_id, story_key, session)
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8")).get("signal")
        return None if saved is None else signal_from_json(saved)

    def known(ident: str) -> bool:
        try:
            index.get_by_id(ident)
        except SpecLookupError:
            return False
        return True

    folder = story_questions_dir(config, run_id, story_key)
    known_answers = answered if answered is not None else _answered(config, run_id, story_key)
    signal = from_questions(folder, known_answers, known)
    if signal is not None and signal.detector == "question":
        signal = StopSignal(
            signal.code,
            f"{label} raised a question: {signal.reason}",
            signal.detector,
            {**dict(signal.details), "question": signal.reason},
            question_id=signal.question_id,
        )
    _write_json(path, {"session": session, "signal": signal_to_json(signal)})
    return signal


def question_wins(question: StopSignal | None, other: StopSignal | None) -> StopSignal | None:
    """A question stops the chain unless the session's other stop is ``STUCK-SAFETY``."""
    return _wins(question, other)


def _wins(question: StopSignal | None, other: StopSignal | None) -> StopSignal | None:
    """A question stops the chain unless the session's other stop is ``STUCK-SAFETY``."""
    if question is None:
        return other
    if other is not None and other.code == StopCode.SAFETY:
        return other
    return question


def run_story_tests(
    spec: StoryTestSpec,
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
) -> StoryTestsOutcome:
    """Walk ``spec``'s test chain to approval or escalation (see the module docstring).

    Repeat-safe: every writer round and reviewer session is reused from its files, so a
    rerun takes the same path and starts only the sessions not yet saved. An escalation
    is returned, not written: the caller records it (the stage-4 node does).
    """
    tries = config.limits.attempts_per_check
    common: dict[str, Any] = {
        "config": config,
        "index": index,
        "run_id": run_id,
        "worktree": worktree,
        "runner": runner,
        "test_paths": test_paths,
        "on_record": on_record,
        "on_cost": on_cost,
        "on_event": on_event,
        "tracing": tracing,
    }
    reviews: list[TestReviewResult] = []
    findings: list[dict[str, str]] = []
    rejections = 0
    writer_attempt = 0
    restarts = 0
    loops = 0  # fresh writer retries after a loop stop (decision 0121)
    carry: list[str] = []
    previous: dict[str, Any] | None = None
    answers = read_owner_answers(config, run_id, spec.key)
    used = 0  # owner answers consumed so far (decision 0103)
    reopens = read_reopens(config, run_id, spec.key)
    reopened = 0  # reopens consumed so far, one per approval (decision 0105)
    review_only = False
    written: StoryTests | None = None
    # The newest round whose tests were committed, and whether the round about to run
    # answers the owner (decision 0124).
    last_committed: StoryTests | None = None
    after_answer = False
    skipped = superseded_rounds(config, run_id, spec.key)  # decision 0108
    superseded_answers = len(read_superseded_answers(config, run_id, spec.key))
    while True:
        stop: StopSignal | None = None
        # Decision 0107: a guard stopped the writer, but its round still wrote and
        # committed tests. An owner answer then sends those tests to a fresh review.
        committed_guard_stop = False
        if not review_only or written is None:
            writer_attempt += 1
            while writer_attempt in skipped:
                writer_attempt += 1
            written = write_story_tests(
                spec,
                attempt=writer_attempt,
                findings=findings,
                carry_files=carry,
                previous_session=previous,
                **common,
            )
            guard = _writer_stop(config, written)
            asked = question_stop(
                config,
                index,
                run_id,
                spec.key,
                f"write-{writer_attempt}",
                f"test writer round {writer_attempt}",
            )
            stop = _wins(asked, guard)
            committed_guard_stop = (
                stop is not None
                and stop is guard
                and written.status == "written"
                and written.commit is not None
            )
            if written.commit is not None:
                last_committed = written
            if (
                stop is None
                and after_answer
                and last_committed is not None
                and written.problems == (NO_CHANGE_PROBLEM,)
            ):
                # Decision 0124 (owner): the round answering the owner ended done and
                # kept the committed tests as they are. That is not a rejection: those
                # tests go to a fresh review.
                if on_event is not None:
                    on_event(
                        TESTS_UNCHANGED_EVENT,
                        f"{spec.key}: writer round {writer_attempt} kept the committed tests "
                        f"of round {last_committed.attempt}; they go to a fresh review",
                        {"attempt": writer_attempt, "kept_round": last_committed.attempt},
                    )
                written = last_committed
            after_answer = False
        review_only = False
        if stop is None and context_stopped(config, run_id, spec.key, writer_attempt):
            # Decision 0100: a round that ran out of context is continued by a fresh
            # session, from the files already in the worktree; it is not a rejection.
            restarts += 1
            cap = config.limits.context_restarts  # ``None`` = no cap (decision 0110)
            if cap is None or restarts <= cap:
                carry = sorted({*carry, *written.files})
                previous = {
                    "attempt": writer_attempt,
                    "files": carry,
                    "reason": "the session ran out of context before it finished",
                }
                summary = context_summary_of(config, run_id, spec.key, writer_attempt)
                if summary:
                    previous["contextSummary"] = summary  # decision 0110
                continue
            stop = StopSignal(
                StopCode.LIMIT,
                f"the test writer ran out of context {restarts} time(s); at most "
                f"{config.limits.context_restarts} restart(s) are allowed",
                "limit",
                {"limit": "context_restarts", "restarts": restarts},
            )
        if stop is None and writer_looped(config, run_id, spec.key, writer_attempt):
            # Decision 0121 (owner): a writer stuck in a loop gets one fresh round with
            # the same findings, not counted as a rejection; the next loop escalates.
            loops += 1
            if loops <= LOOP_RETRIES:
                carry, previous = [], None
                continue
            stop = StopSignal(
                StopCode.LIMIT,
                f"the test writer was stuck in a loop again after {LOOP_RETRIES} fresh retry(ies)",
                "limit",
                {"limit": "loop", "loop_retries": LOOP_RETRIES, "attempt": writer_attempt},
            )
        carry, previous = [], None
        review: TestReviewResult | None = None
        reviewer_side = False
        if stop is None and written.status == "written":
            reviewer_asked: StopSignal | None = None
            for _ in range(tries):
                review = review_story_tests(
                    spec, attempt=len(reviews) + 1, writer_attempt=writer_attempt, **common
                )
                reviews.append(review)
                reviewer_asked = question_stop(
                    config,
                    index,
                    run_id,
                    spec.key,
                    f"review-{review.attempt}",
                    f"test reviewer session {review.attempt}",
                )
                if reviewer_asked is not None or review.status != "invalid":
                    break
            assert review is not None
            reviewer_side = review.status in ("invalid", "stopped") or reviewer_asked is not None
            review_safety = review.status == "stopped" and review.stop_code == StopCode.SAFETY.value
            if reviewer_asked is not None and not review_safety:
                # Decision 0135: the reviewer's question stops the chain, whatever its
                # verdict; the answer gives a fresh reviewer the same tests.
                stop = reviewer_asked
            elif review.status == "invalid":
                stop = StopSignal(
                    StopCode.RETRY_LIMIT,
                    f"{tries} test reviewer session(s) gave no usable verdict",
                    "retry_limit",
                    {"limit": "attempts_per_check", "problems": list(review.problems)},
                )
            elif review.status == "stopped":
                stop = StopSignal(
                    StopCode(review.stop_code or StopCode.POLICY.value),
                    review.problems[0] if review.problems else "the test reviewer was stopped",
                    "guard" if review.stop_code == StopCode.SAFETY.value else "check",
                    {"session": review.session},
                )
        if stop is None:
            if review is not None and review.status == "approved":
                if reopened < len(reopens):
                    # Decision 0105: the owner reopened the tests this approval locked.
                    # A new writer round with the reopen's findings, then a fresh review.
                    findings = [dict(f) for f in reopens[reopened]["findings"]]
                    reopened += 1
                    rejections, restarts, loops = 0, 0, 0
                    continue
                return StoryTestsOutcome("approved", NEXT_LOCK, written, tuple(reviews), None)
            rejections += 1
            findings = (
                [dict(f) for f in review.findings]
                if review is not None
                else [{"cites": CODE_CHECK_CITE, "text": p} for p in written.problems]
            )
            max_rewrites = config.limits.test_rewrites
            if next_test_step(rejections, review, max_rewrites) == NEXT_WRITE:
                continue
            stop = StopSignal(
                StopCode.RETRY_LIMIT,
                f"the story's tests were rejected {rejections} time(s); "
                f"at most {max_rewrites} rewrite(s) are allowed",
                "retry_limit",
                {"limit": "test_rewrites", "findings": findings},
            )
        if used < len(answers):
            # Decision 0103: the owner answered this escalation. A reviewer that gave no
            # usable verdict gets fresh tries on the same tests, and so do tests a
            # guard-stopped writer still committed (decision 0107); anything else is a
            # new writer round with the answer as its finding. Both read ``owner_answers``.
            # A STUCK-SAFETY stop goes on too, but only after a person answered it on its
            # issue: the factory never clears one by itself (owner, decision 0120).
            answer = str(answers[used]["answer"])
            used += 1
            rejections, restarts, loops = 0, 0, 0
            if reviewer_side or committed_guard_stop:
                review_only = True
            else:
                findings = [{"cites": OWNER_ANSWER_CITE, "text": answer}]
                after_answer = True
            continue
        request = EscalationRequest(
            # A question keeps the ID its file carries (decision 0135). Otherwise, answers
            # set aside under ``superseded/`` still count, so a new escalation never takes
            # the ID of one already answered (decision 0124).
            escalation_id=stop.question_id
            or tests_escalation_id(run_id, spec.key, used + superseded_answers),
            run_id=run_id,
            story_key=spec.key,
            task_key="",
            step=STEP,
            code=stop.code,
            reason=stop.reason,
            detector=stop.detector,
            details=dict(stop.details),
            question_id=stop.question_id,
        )
        return StoryTestsOutcome("escalated", NEXT_ESCALATE, written, tuple(reviews), request)


__all__ = [
    "CODE_CHECK_CITE",
    "MAX_REWRITES",
    "NEXT_ESCALATE",
    "NEXT_LOCK",
    "NEXT_WRITE",
    "OWNER_ANSWER_CITE",
    "REVIEW_INVALID_EVENT",
    "SESSION_EVENT",
    "SESSION_STARTED_EVENT",
    "STEP",
    "TESTS_APPROVED_EVENT",
    "TESTS_ESCALATED_EVENT",
    "TESTS_REJECTED_EVENT",
    "StoryAnswerError",
    "StoryTestsOutcome",
    "TestFinding",
    "TestReview",
    "TestReviewResult",
    "answer_story_tests",
    "bundle_path",
    "check_review",
    "known_cites",
    "next_test_step",
    "read_review",
    "result_path",
    "review_bundle",
    "review_story_tests",
    "run_story_tests",
    "session_path",
    "tests_escalation_id",
]
