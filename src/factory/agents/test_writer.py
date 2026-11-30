"""Stage 4's test writer: one session writes a story's tests (brief §3, §7.6; decision 0061).

:func:`write_story_tests` runs one test-writer session for one story, in the story's
worktree, before any task of the story is built:

1. The story bundle (:func:`story_bundle`) holds the story, its tasks (goal, layer, files,
   test IDs), the tests it must have (:func:`required_test_ids`), the exact text of the
   story's ACs and the BRs its tasks cite, the pack's test plan (the one
   ``NN-test-plan.md`` in ``build-input/``), the design sections that name a task file or
   one of those IDs, and the paths the session may write (the locked test paths, §7.7).
2. The session runs on the test writer's tier (moderate, §7.16). The worktree is
   snapshotted around it, so the changed files come from git, not from the agent.
3. Code checks the result (:func:`check_story_tests`): the session ended ``done``, it
   changed only test paths, and the story's test files carry every required tag
   (``@AC-xxx``, ``@AC-xxx:<slice>``) and contain each tag's test-name filter
   (``ac_xxx__``, ``ac_xxx__<slice>__``; decision 0033), so the test runner can select
   them.
4. The orchestrator commits the changed test files alone on the story branch (only after
   a ``done`` session), then sends the §7.8 handoff record with that commit in
   ``verified.commit`` to ``on_record``.

Files go to ``config.story_tests_dir(run, story)``: ``write-<n>.json`` (the session, as
RPI session files are) and ``result-<n>.json`` (:class:`StoryTests`). Both make a rerun
safe: a saved result is returned as it is, and a saved session is reused instead of
running a new one. ``attempt`` numbers the writer's rounds; a later round (after a code
check or the reviewer rejected the tests, E3-S2-T2) gets the findings in its bundle.

Pack text, Jira text, and the agent's files are data; nothing here follows them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from factory.agents.guard_checks import DEFAULT_TEST_PATHS, matches_entries
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.checks.limits import CostEntry, CostSink
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus
from factory.graph.worktree import (
    changed_between,
    commit_paths,
    head_commit,
    last_commit_of,
    merge_base,
)
from factory.jira.plan_loader import JiraPlan, Story, Task, TestId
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
from factory.rpi.test_runner import (
    ContainerExecutor,
    filter_name,
    list_test_files,
    tag_pattern,
)
from factory.spec.bundles import BUNDLE_SCHEMA, BundleBuilder, BundleError, quote_entry
from factory.spec.index import SpecIndex, SpecLookupError

#: The step name in session files, bundle names, events, and traces.
STEP = "write_tests"
ROLE = Role.TEST_WRITER
#: A pack's test plan: the one ``build-input/`` file named like ``05-test-plan.md``.
TEST_PLAN_NAME = re.compile(r"\d+-test-plan\.md")
RESULT_SCHEMA = "factory-story-tests/1"
#: The code-check problem of a round that changed no test file (decision 0124 keys on it).
NO_CHANGE_PROBLEM = "the session changed no test file"

#: Event kinds. The start event is not progress for the stall watchdog (decision 0047).
SESSION_STARTED_EVENT = "test_writer_session_started"
SESSION_EVENT = "test_writer_session"
TESTS_WRITTEN_EVENT = "tests_written"
TESTS_CHECK_FAILED_EVENT = "tests_check_failed"
NOTES_DROPPED_EVENT = "record_notes_dropped"

Status = Literal["written", "failed"]


class TestWriterError(Exception):
    """The test writer cannot start: no single test plan, or a bundle cannot be built."""

    __test__ = False  # not a pytest test class


# --- what the story needs ----------------------------------------------------------------


def required_test_ids(tasks: Sequence[Task], known: Callable[[str], bool]) -> tuple[TestId, ...]:
    """The tests a story must have, in plan order (brief §7.4, decision 0011).

    One plain ``@AC-xxx`` per AC of the story's tasks, then every ``@AC-xxx:<slice>`` a
    task lists. An AC that ``known`` refuses (the pack lacks it: a drift escalation) is
    left out.
    """
    out: dict[TestId, None] = {}
    for task in tasks:
        for ac in task.ac_ids:
            if known(ac):
                out[TestId(ac)] = None
    for task in tasks:
        for test_id in task.test_ids:
            if test_id.slice and known(test_id.ac_id):
                out[test_id] = None
    return tuple(out)


@dataclass(frozen=True)
class StoryTestSpec:
    """One story's test-writing inputs from the run plan; IDs the pack lacks are left out."""

    __test__ = False  # not a pytest test class

    story: Story
    tasks: tuple[Task, ...]
    ac_ids: tuple[str, ...]
    br_ids: tuple[str, ...]
    required: tuple[TestId, ...]

    @property
    def key(self) -> str:
        return self.story.key

    @classmethod
    def from_plan(cls, plan: JiraPlan, story_key: str, index: SpecIndex) -> StoryTestSpec:
        story = next((s for s in plan.stories if s.key == story_key), None)
        if story is None:
            raise TestWriterError(f"the run plan has no story {story_key}")
        tasks = plan.tasks_of(story_key)

        def known(ident: str) -> bool:
            try:
                index.get_by_id(ident)
            except SpecLookupError:
                return False
            return True

        acs = tuple(dict.fromkeys(a for t in tasks for a in t.ac_ids if known(a)))
        brs = tuple(dict.fromkeys(b for t in tasks for b in t.br_ids if known(b)))
        return cls(story, tasks, acs, brs, required_test_ids(tasks, known))


def find_test_plan(pack_path: Path) -> Path:
    """The pack's test plan: the single ``build-input/NN-test-plan.md``."""
    folder = pack_path / "build-input"
    found = (
        sorted(p for p in folder.iterdir() if p.is_file() and TEST_PLAN_NAME.fullmatch(p.name))
        if folder.is_dir()
        else []
    )
    if len(found) != 1:
        names = ", ".join(p.name for p in found) or "none"
        raise TestWriterError(
            f"build-input/ must hold exactly one NN-test-plan.md test plan; found {names}"
        )
    return found[0]


def story_bundle(
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    spec: StoryTestSpec,
    *,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    findings: Sequence[Mapping[str, Any]] = (),
    previous_session: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The test writer's bundle for ``spec`` as a JSON object (see the module docstring).

    ``previous_session`` (decision 0100) names the round that ran out of context and the
    test files it left in the worktree, so this session continues from them."""
    plan_file = find_test_plan(config.pack_path)
    files = tuple(dict.fromkeys(f for t in spec.tasks for f in t.files))
    try:
        quotes = [quote_entry(index.get_by_id(i)) for i in (*spec.ac_ids, *spec.br_ids)]
        design = BundleBuilder(config, index, run_id).design_sections(
            files, (*spec.ac_ids, *spec.br_ids)
        )
    except (SpecLookupError, BundleError) as error:
        raise TestWriterError(f"cannot build {spec.key}'s test-writer bundle: {error}") from None
    bundle: dict[str, Any] = {
        "schema": BUNDLE_SCHEMA,
        "step": STEP,
        "run_id": run_id,
        "story": {
            "key": spec.story.key,
            "summary": spec.story.summary,
            "epic_key": spec.story.epic_key,
        },
        "tasks": [
            {
                "key": t.key,
                "goal": t.summary,
                "layer": t.layer,
                "files": list(t.files),
                "test_ids": [str(i) for i in t.test_ids if i.ac_id in spec.ac_ids],
            }
            for t in spec.tasks
        ],
        "required_tests": [
            {"tag": str(test_id), "name_contains": filter_name(test_id)}
            for test_id in spec.required
        ],
        "spec": quotes,
        "test_plan": {
            "file": plan_file.name,
            "text": plan_file.read_text(encoding="utf-8"),
        },
        "design_sections": design,
        "test_paths": list(test_paths),
    }
    if findings:
        bundle["revision"] = {"findings": json.loads(json.dumps(list(findings)))}
    if previous_session is not None:
        bundle["previous_session"] = json.loads(json.dumps(dict(previous_session)))
    # Stage-4 answers (decision 0103), then reopens of the locked tests (decision 0105).
    # A factory reopen for a rebuild round (decision 0137) answers nothing: its findings
    # reach the writer as the round's ``revision`` only.
    answers = [
        *read_owner_answers(config, run_id, spec.key),
        *(r for r in read_reopens(config, run_id, spec.key) if r["escalation_id"] is not None),
    ]
    if answers:
        # An answer to a session's question carries the question (decision 0135).
        bundle["owner_answers"] = [
            {
                "escalation": a["escalation_id"],
                **({"question": a["question"]} if a.get("question") else {}),
                "answer": a["answer"],
            }
            for a in answers
        ]
    return bundle


def owner_answer_path(config: FactoryConfig, run_id: str, story_key: str, number: int) -> Path:
    """The ``number``-th owner answer to the story's stage-4 escalation (decision 0103)."""
    return config.story_tests_dir(run_id, story_key) / f"answer-{number}.json"


def _numbered(config: FactoryConfig, run_id: str, story_key: str, prefix: str) -> list[Any]:
    folder = config.story_tests_dir(run_id, story_key)
    if not folder.is_dir():
        return []
    found: list[tuple[int, dict[str, Any]]] = []
    for path in folder.glob(f"{prefix}-*.json"):
        suffix = path.stem.removeprefix(f"{prefix}-")
        if suffix.isdigit():
            found.append((int(suffix), json.loads(path.read_text(encoding="utf-8"))))
    return [data for _n, data in sorted(found, key=lambda item: item[0])]


def read_owner_answers(config: FactoryConfig, run_id: str, story_key: str) -> list[dict[str, Any]]:
    """The story's stage-4 owner answers, oldest first (``answer-<n>.json``)."""
    return _numbered(config, run_id, story_key, "answer")


def read_superseded_answers(
    config: FactoryConfig, run_id: str, story_key: str
) -> list[dict[str, Any]]:
    """Owner answers set aside in ``tests/<story>/superseded/`` (decisions 0108, 0124).

    The walk does not use them, but counts them, so a later escalation's ID is new.
    """
    folder = config.story_tests_dir(run_id, story_key) / SUPERSEDED_DIR
    if not folder.is_dir():
        return []
    found = sorted(
        (int(p.stem.removeprefix("answer-")), p)
        for p in folder.glob("answer-*.json")
        if p.stem.removeprefix("answer-").isdigit()
    )
    return [json.loads(p.read_text(encoding="utf-8")) for _n, p in found]


def reopen_path(config: FactoryConfig, run_id: str, story_key: str, number: int) -> Path:
    """The ``number``-th reopen of the story's locked tests (decision 0105)."""
    return config.story_tests_dir(run_id, story_key) / f"reopen-{number}.json"


def read_reopens(config: FactoryConfig, run_id: str, story_key: str) -> list[dict[str, Any]]:
    """The story's reopens of its locked tests, oldest first (``reopen-<n>.json``).

    Each holds ``escalation_id``, ``task_key``, ``answer``, ``author``, ``findings`` (the
    writer round's findings, fixed when the reopen was recorded), and ``superseded_lock``.
    """
    return _numbered(config, run_id, story_key, "reopen")


def bundle_path(config: FactoryConfig, run_id: str, story_key: str) -> Path:
    """``bundles_dir(run, story) / "<story>.write_tests.json"``."""
    return config.bundles_dir(run_id, story_key) / f"{story_key}.{STEP}.json"


# --- checking what the session wrote -----------------------------------------------------


def check_story_tests(
    worktree: Path,
    spec: StoryTestSpec,
    result: SessionResult,
    changed: Sequence[str],
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> list[str]:
    """What is wrong with the story's tests after a writer session; empty when nothing is.

    ``changed`` is the session's ``filesChanged`` from git. The tags are looked for in
    every test file of the worktree, so a later round builds on the earlier ones.
    """
    problems: list[str] = []
    if result.status != SessionStatus.DONE:
        problems.append(f"the test writer session ended {result.status.value}, not done")
    outside = [rel for rel in changed if not matches_entries(rel, test_paths)]
    problems += [
        f"{rel} is outside the test paths; the test writer may change only tests" for rel in outside
    ]
    if not any(matches_entries(rel, test_paths) for rel in changed):
        problems.append(NO_CHANGE_PROBLEM)
    texts = [
        (worktree / rel).read_text(encoding="utf-8", errors="replace")
        for rel in list_test_files(worktree, test_paths)
    ]
    for test_id in spec.required:
        tag = tag_pattern(test_id)
        if not any(tag.search(text) for text in texts):
            problems.append(
                f"{test_id}: no test file contains the exact text {test_id}; the leading @ is"
                " part of the tag (a comment such as '# AC-001' without it does not count)"
            )
        name = filter_name(test_id)
        if not any(name in text for text in texts):
            problems.append(f"{test_id}: no test name contains {name!r} (decision 0033)")
    return problems


# --- the result --------------------------------------------------------------------------


@dataclass(frozen=True)
class StoryTests:
    """The outcome of one test-writer round for one story.

    ``files`` are the test files the session added or changed that exist afterwards, as
    app-relative paths; ``commit`` is the story-branch commit holding them (``None`` when
    nothing was committed). ``status`` is ``written`` when ``problems`` is empty.
    """

    __test__ = False  # not a pytest test class

    story_key: str
    attempt: int
    status: Status
    files: tuple[str, ...]
    commit: str | None
    problems: tuple[str, ...]
    session: str
    record: str
    """The session file, relative to ``workspace_root``."""

    def to_json(self) -> dict[str, Any]:
        return {
            "format": RESULT_SCHEMA,
            "story_key": self.story_key,
            "attempt": self.attempt,
            "status": self.status,
            "files": list(self.files),
            "commit": self.commit,
            "problems": list(self.problems),
            "session": self.session,
            "record": self.record,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> StoryTests:
        if data.get("format") != RESULT_SCHEMA:
            raise ValueError(f"not a {RESULT_SCHEMA} result")
        status = data["status"]
        if status not in ("written", "failed"):
            raise ValueError(f"unknown status {status!r}")
        return cls(
            story_key=str(data["story_key"]),
            attempt=int(data["attempt"]),
            status=status,
            files=tuple(str(f) for f in data["files"]),
            commit=None if data["commit"] is None else str(data["commit"]),
            problems=tuple(str(p) for p in data["problems"]),
            session=str(data["session"]),
            record=str(data["record"]),
        )


def result_path(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> Path:
    return config.story_tests_dir(run_id, story_key) / f"result-{attempt}.json"


def session_path(config: FactoryConfig, run_id: str, story_key: str, attempt: int) -> Path:
    return config.story_tests_dir(run_id, story_key) / f"write-{attempt}.json"


SUPERSEDED_DIR = "superseded"
_WRITE_FILE = re.compile(r"^write-(\d+)\.json$")


def superseded_rounds(config: FactoryConfig, run_id: str, story_key: str) -> frozenset[int]:
    """Writer round numbers set aside in ``tests/<story>/superseded/`` (decision 0108).

    The stage-4 walk never reuses these numbers: their sessions keep their records and
    costs, and a fresh round takes the next free number.
    """
    folder = config.story_tests_dir(run_id, story_key) / SUPERSEDED_DIR
    if not folder.is_dir():
        return frozenset()
    found = (_WRITE_FILE.match(p.name) for p in folder.iterdir())
    return frozenset(int(m.group(1)) for m in found if m)


def read_story_tests(
    config: FactoryConfig, run_id: str, story_key: str, attempt: int = 1
) -> StoryTests | None:
    """The saved result of round ``attempt``, or ``None``."""
    path = result_path(config, run_id, story_key, attempt)
    if not path.is_file():
        return None
    return StoryTests.from_json(json.loads(path.read_text(encoding="utf-8")))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def _no_event(kind: str, message: str, data: dict[str, Any]) -> None:
    return None


# --- the session -------------------------------------------------------------------------


#: Event when the orchestrator formatted a round's test files (decision 0094).
TESTS_FORMATTED_EVENT = "tests_formatted"
#: Event when stage 4 committed formatting of the story's tests before the lock (0127).
TESTS_FORMATTED_BEFORE_LOCK_EVENT = "tests_formatted_before_lock"


def format_before_lock(
    config: FactoryConfig,
    worktree: Path,
    story_key: str,
    *,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    executor: ContainerExecutor | None = None,
    emit: EventSink | None = None,
) -> str | None:
    """Format every test file the story's branch changed, and commit what changed.

    Run once, just before the lock (decision 0127). The files are the test-path files that
    differ between the merge base with ``app_default_branch`` and ``HEAD``. A formatter
    failure is only an event, and the lock goes ahead. Returns the commit, or ``None``
    when nothing changed.
    """
    base = merge_base(worktree, config.app_default_branch)
    files = [
        rel
        for rel in changed_between(worktree, base, head_commit(worktree))
        if matches_entries(rel, test_paths) and (worktree / rel).is_file()
    ]
    if not files:
        return None
    problems = format_tests(config, worktree, files, executor=executor, emit=None)
    if problems:
        if emit is not None:
            emit(
                TESTS_FORMATTED_BEFORE_LOCK_EVENT,
                f"{story_key}: the formatter failed before the lock; tests locked as they are",
                {"problems": problems},
            )
        return None
    message = f"{story_key}: format tests before the lock\n\nDecision 0127.\n"
    commit = commit_paths(worktree, files, message)
    if commit is not None and emit is not None:
        emit(
            TESTS_FORMATTED_BEFORE_LOCK_EVENT,
            f"{story_key}: test files formatted and committed before the lock",
            {"commit": commit, "files": files},
        )
    return commit


def format_tests(
    config: FactoryConfig,
    worktree: Path,
    files: Sequence[str],
    *,
    executor: ContainerExecutor | None = None,
    emit: EventSink | None = None,
) -> list[str]:
    """Run ``test_runner.format_tests`` on ``files``; the problems (none when it passed).

    One container of ``builder.image`` with the worktree at ``/workspace``, on
    ``test_runner.network``, ``{files}`` replaced by the shell-quoted paths. Nothing runs
    when the key is not set. The tool rewrites the files in place; the caller commits.
    """
    from factory.checks.formatting import format_files

    runner = config.test_runner
    command = runner.format_tests if runner is not None else None
    done = format_files(config, worktree, files, command, executor=executor)
    if done.problems:
        return [p.replace("formatter failed", "format_tests failed", 1) for p in done.problems]
    if done.ran and emit is not None:
        emit(
            TESTS_FORMATTED_EVENT,
            f"{len(done.files)} test file(s) formatted",
            {"files": list(done.files)},
        )
    return []


def write_story_tests(
    spec: StoryTestSpec,
    *,
    config: FactoryConfig,
    index: SpecIndex,
    run_id: str,
    worktree: Path,
    runner: AgentRunner,
    attempt: int = 1,
    findings: Sequence[Mapping[str, Any]] = (),
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
    carry_files: Sequence[str] = (),
    previous_session: Mapping[str, Any] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
    tracing: Tracing | None = None,
    snapshot: Callable[[Path], WorktreeSnapshot] = snapshot_worktree,
    executor: ContainerExecutor | None = None,
) -> StoryTests:
    """Run (or finish, or reuse) round ``attempt`` of ``spec``'s test writer.

    Safe to repeat: a saved result is returned without doing anything; a saved session is
    reused, and the commit, record, and cost it leads to are each written once.

    With ``test_runner.format_tests`` set (decision 0094), a round that passes its code
    checks has its test files formatted by that command before they are committed, so the
    reviewer reads, and the lock records, formatter-clean tests. ``executor`` runs it
    (default :class:`~factory.rpi.test_runner.DockerExecutor`).
    """
    saved = read_story_tests(config, run_id, spec.key, attempt)
    if saved is not None:
        return saved
    emit = on_event or _no_event
    name = session_name(run_id, spec.key, None, ROLE, attempt)
    session_file = session_path(config, run_id, spec.key, attempt)
    rel_session = session_file.resolve().relative_to(config.workspace_root.resolve()).as_posix()

    if session_file.is_file():
        record = json.loads(session_file.read_text(encoding="utf-8"))
        result = SessionResult.model_validate(record["result"])
        changes: dict[str, Any] = dict(record["worktree"])
        tier = str(record["model"]["tier"])
    else:
        model = ModelSpec.for_role(config, ROLE)
        tier = model.tier
        path = bundle_path(config, run_id, spec.key)
        _write_json(
            path,
            story_bundle(
                config,
                index,
                run_id,
                spec,
                test_paths=test_paths,
                findings=findings,
                previous_session=previous_session,
            ),
        )
        before = snapshot(worktree)
        emit(
            SESSION_STARTED_EVENT,
            f"{spec.key}: test writer session {attempt} started",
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
                "bundle": path.resolve().relative_to(config.workspace_root.resolve()).as_posix(),
                "model": model.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "worktree": changes,
            },
        )
        emit(
            SESSION_EVENT,
            f"{spec.key}: test writer session {attempt} ended {result.status.value}",
            {
                "step": STEP,
                "session": attempt,
                "role": ROLE.value,
                "model": model.model,
                "record": rel_session,
            },
        )
    if on_cost is not None:
        on_cost(CostEntry.from_result(name, spec.key, None, ROLE, tier, result))

    # A continuation round (decision 0100) also owns the files the stopped rounds wrote.
    carried = [f for f in carry_files if (worktree / f).is_file()]
    changed = sorted({*carried, *(str(p) for p in changes["filesChanged"])})
    in_tests = [rel for rel in changed if matches_entries(rel, test_paths)]
    problems = check_story_tests(worktree, spec, result, changed, test_paths)
    if result.status == SessionStatus.DONE and in_tests:
        # Before every commit, also of a round that failed its checks (decision 0127): a
        # later round may keep this one's files, and they are locked as they are.
        problems += format_tests(config, worktree, in_tests, executor=executor, emit=emit)

    commit: str | None = None
    if result.status == SessionStatus.DONE and in_tests:
        message = f"{spec.key}: tests from test writer session {attempt}\n\nRun {run_id}\n"
        commit = commit_paths(worktree, in_tests, message) or last_commit_of(worktree, in_tests)
    elif changes.get("commit"):
        commit = str(changes["commit"])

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

    outcome = StoryTests(
        story_key=spec.key,
        attempt=attempt,
        status="failed" if problems else "written",
        files=tuple(rel for rel in in_tests if (worktree / rel).is_file()),
        commit=commit,
        problems=tuple(problems),
        session=name,
        record=rel_session,
    )
    _write_json(result_path(config, run_id, spec.key, attempt), outcome.to_json())
    if problems:
        emit(
            TESTS_CHECK_FAILED_EVENT,
            f"{spec.key}: the written tests fail {len(problems)} check(s)",
            {"attempt": attempt, "problems": list(problems), "files": list(outcome.files)},
        )
    else:
        emit(
            TESTS_WRITTEN_EVENT,
            f"{spec.key}: {len(outcome.files)} test file(s) written",
            {"attempt": attempt, "files": list(outcome.files), "commit": commit},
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
    """Run the session (no structured output: the files are the output), traced when on."""
    if tracing is None:
        return runner.run_session(ROLE, bundle, story_key, model, None)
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
        result = runner.run_session(ROLE, bundle, story_key, model, None)
        tracing.end_session(span, result)
    return result


__all__ = [
    "NOTES_DROPPED_EVENT",
    "SESSION_EVENT",
    "SESSION_STARTED_EVENT",
    "STEP",
    "SUPERSEDED_DIR",
    "TESTS_CHECK_FAILED_EVENT",
    "TESTS_WRITTEN_EVENT",
    "StoryTestSpec",
    "StoryTests",
    "TestWriterError",
    "bundle_path",
    "check_story_tests",
    "find_test_plan",
    "list_test_files",
    "read_story_tests",
    "required_test_ids",
    "result_path",
    "session_path",
    "story_bundle",
    "superseded_rounds",
    "write_story_tests",
]
