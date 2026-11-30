"""Graph nodes for the eleven stages of one cycle (brief §3).

Most nodes here are stubs: they log their entry and record the stage they entered, and
change nothing else. Later tasks replace each stub with the real stage; the real stage-3
node is :func:`make_import_plan_node` (E3-S1-T1). Each node must stay safe to repeat,
because LangGraph reruns an interrupted node from its start (brief §7.1).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any, NotRequired, Protocol, TypedDict

from factory.graph.state import (
    STAGES,
    EscalationRef,
    EscalationStatusValue,
    RunState,
    RunStatusValue,
    Stage,
    StoryState,
    TaskState,
)
from factory.graph.story_order import active_story

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.orm import Session, sessionmaker

    from factory.agents.runner import AgentRunner
    from factory.agents.test_writer import StoryTestSpec
    from factory.checks.limits import CostSink
    from factory.config import FactoryConfig
    from factory.escalation.stop_codes import EscalationRequest
    from factory.observability.events import EventSink
    from factory.observability.tracing import Tracing
    from factory.records.sink import RecordSink
    from factory.spec import SpecIndex

logger = logging.getLogger(__name__)


class StageUpdate(TypedDict):
    """What a node returns: the stage it entered, plus any state it changed."""

    stage: Stage
    status: NotRequired[RunStatusValue]
    stories: NotRequired[dict[str, StoryState]]
    tasks: NotRequired[dict[str, TaskState]]
    escalations: NotRequired[dict[str, EscalationRef]]
    #: Story keys sent back to ``build`` (a no-go that reopens stories, decision 0091).
    reopened: NotRequired[list[str]]


class Node(Protocol):
    """A stage node. The parameter is named ``state`` to match LangGraph's node protocol."""

    __name__: str

    def __call__(self, state: RunState) -> StageUpdate: ...


def _stub(stage: Stage) -> Node:
    def node(state: RunState) -> StageUpdate:
        logger.info("run %s: entering stage %s", state["run_id"], stage)
        return {"stage": stage}

    node.__name__ = stage
    node.__qualname__ = stage
    node.__doc__ = f"Stub for stage {STAGES.index(stage)} ({stage}): logs entry only."
    return node


NODES: dict[Stage, Node] = {stage: _stub(stage) for stage in STAGES}
"""One node per stage, in stage order. Node names equal stage names."""


# --- stage 3: Jira import (E3-S1-T1) ------------------------------------------------------

#: Event kinds the import writes.
PLAN_IMPORTED_EVENT = "jira_plan_imported"
PLAN_IMPORT_FAILED_EVENT = "jira_plan_import_failed"
DRIFT_ESCALATED_EVENT = "drift_escalated"


def _no_event(kind: str, message: str, data: dict[str, Any]) -> None:
    return None


def make_import_plan_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    on_event: EventSink | None = None,
    track_jira: bool = True,
) -> Node:
    """The stage-3 node: import the Jira plan into the run (decision 0060).

    It loads and checks the recording in ``config.jira.recording_dir`` (or reuses the
    run's ``plan.json`` when the recording hash is unchanged), writes ``plan.json``,
    commits ``plan/plan.md`` in the app clone, creates the story and task rows, and opens
    one ``STUCK-MISSING-INFO`` escalation per drift subject. The run's ``stories``,
    ``tasks``, and ``escalations`` state come from the rows, so a rerun reports what the
    database holds. A plan that fails to load or fails a check ends the run ``failed``;
    a recording changed since the run imported it raises
    :class:`~factory.jira.importer.JiraPlanChangedError`, so the run stays resumable.

    ``index`` is the pack's spec index, or a callable giving it (default: built from
    ``config.pack_path``). ``on_escalation`` gets each drift request after its row is
    committed, on every run of the node, so it must be repeat-safe (the escalation
    flow is). ``track_jira`` writes To Do for every story and task (brief §7.14).
    """
    from factory.db.models import Escalation, Run
    from factory.jira.importer import (
        JiraPlanChangedError,
        PlanImportError,
        commit_plan_to_app,
        drift_escalations,
        import_plan,
        persist_plan,
        read_run_plan,
        record_drift_escalations,
        recording_hash,
        write_run_plan,
    )
    from factory.jira.tracker import JiraProgress
    from factory.spec import build_spec_index

    emit = on_event or _no_event
    cached: list[SpecIndex] = []

    def spec_index() -> SpecIndex:
        if not cached:
            if index is None:
                cached.append(build_spec_index(config.pack_path))
            elif callable(index):
                cached.append(index())
            else:
                cached.append(index)
        return cached[0]

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage jira_import", run_id)
        try:
            current = recording_hash(config.jira.recording_dir)
            run_plan = read_run_plan(config, run_id)
            if run_plan is not None and run_plan.jira_file_hash != current:
                raise JiraPlanChangedError(run_id, run_plan.jira_file_hash, current)
            if run_plan is None:
                run_plan = import_plan(config.jira.recording_dir, spec_index(), config)
                write_run_plan(run_plan, config, run_id)
            commit = commit_plan_to_app(run_plan, config, run_id)  # refuses a used app repo
        except PlanImportError as error:
            emit(
                PLAN_IMPORT_FAILED_EVENT,
                f"the Jira plan cannot be imported: {len(error.problems)} problem(s)",
                {"problems": error.problems},
            )
            return {"stage": "jira_import", "status": "failed"}

        requests = drift_escalations(run_plan, run_id, spec_index())
        stories: dict[str, StoryState] = {}
        tasks: dict[str, TaskState] = {}
        escalations: dict[str, EscalationRef] = {}
        with session_factory() as session, session.begin():
            run = session.get(Run, uuid.UUID(run_id))
            if run is None:
                raise RuntimeError(f"run {run_id} has no runs row; stage 0 makes it")
            rows = persist_plan(run_plan, run, session)
            written = record_drift_escalations(requests, run, rows.tasks, session)
            for story in run_plan.plan.stories:
                stories[story.key] = {
                    "jira_key": story.key,
                    "status": rows.stories[story.key].status.value,
                    "task_keys": [t.key for t in run_plan.story_tasks(story.key)],
                }
            for task in (*run_plan.plan.tasks, *run_plan.rebuild):
                row = rows.tasks[task.key]
                tasks[task.key] = {
                    "jira_key": task.key,
                    "story_key": task.story_key,
                    "status": row.status.value,
                    "risk": row.risk.value,
                    "depends_on": list(task.depends_on),
                    "attempts": 0,
                }
            for request, _ids in requests:
                found = session.get(Escalation, uuid.UUID(request.escalation_id))
                assert found is not None  # just written or found
                ref: EscalationRef = {
                    "id": request.escalation_id,
                    "kind": "escalation",
                    "status": found.status.value,
                    "stop_code": request.code.value,
                }
                if request.task_key:
                    ref["task_key"] = request.task_key
                escalations[request.escalation_id] = ref

        for request, _ids in requests:
            if request.escalation_id in written:
                emit(
                    DRIFT_ESCALATED_EVENT,
                    f"{request.task_key or 'run'}: {request.reason}",
                    {
                        "escalation_id": request.escalation_id,
                        "stop_code": request.code.value,
                        "subjects": list(request.details["subjects"]),
                    },
                )
            if on_escalation is not None:
                on_escalation(request)
        if track_jira:
            JiraProgress.for_run(config, run_id).imported(run_plan.plan)
        emit(
            PLAN_IMPORTED_EVENT,
            f"imported {len(stories)} stories and {len(tasks)} tasks from Jira project "
            f"{run_plan.project_key}",
            {
                "jira_file_hash": run_plan.jira_file_hash,
                "stories": len(stories),
                "tasks": len(tasks),
                "drift_escalations": len(requests),
                "app_commit": commit,
            },
        )
        return {
            "stage": "jira_import",
            "stories": stories,
            "tasks": tasks,
            "escalations": escalations,
        }

    node.__name__ = "jira_import"
    node.__qualname__ = "jira_import"
    return node


# --- stage 4: tests (E3-S2-T1 the test writer, E3-S2-T2 the reviewer) ---------------------

#: Story statuses whose tests stage 4 does not write.
_NO_TESTS: frozenset[str] = frozenset({"escalated", "done"})


class _StorySetup:
    """What the story nodes share: the spec index, the record sink, and event sinks."""

    def __init__(
        self,
        config: FactoryConfig,
        session_factory: sessionmaker[Session],
        index: SpecIndex | Callable[[], SpecIndex] | None,
        on_record: RecordSink | None,
        on_event: Callable[[str], EventSink] | None,
    ) -> None:
        from factory.records.sink import database_record_sink

        self.config = config
        self.session_factory = session_factory
        self._index = index
        self._cached: list[SpecIndex] = []
        self._on_event = on_event
        self.record_sink = (
            on_record if on_record is not None else database_record_sink(session_factory)
        )

    def spec_index(self) -> SpecIndex:
        from factory.spec import build_spec_index

        if not self._cached:
            if self._index is None:
                self._cached.append(build_spec_index(self.config.pack_path))
            elif callable(self._index):
                self._cached.append(self._index())
            else:
                self._cached.append(self._index)
        return self._cached[0]

    def story_id(self, run_id: str, story_key: str) -> uuid.UUID | None:
        from sqlalchemy import select

        from factory.db.models import Story as StoryRow

        with self.session_factory() as session:
            return session.scalar(
                select(StoryRow.id).where(
                    StoryRow.run_id == uuid.UUID(run_id), StoryRow.jira_key == story_key
                )
            )

    def story_events(self, run_id: str, story_key: str) -> EventSink:
        from factory.observability.events import EventContext, database_event_sink

        if self._on_event is not None:
            return self._on_event(story_key)
        context = EventContext(uuid.UUID(run_id), self.story_id(run_id, story_key))
        return database_event_sink(self.session_factory, context)

    def stories(self, state: RunState) -> Iterator[tuple[StoryTestSpec, StoryState, Path]]:
        """Each story stage 4 works on, in plan order, with its worktree made."""
        from factory.agents.test_writer import StoryTestSpec
        from factory.graph.worktree import create_worktree, ensure_app_clone
        from factory.jira.importer import read_run_plan

        run_id = state["run_id"]
        run_plan = read_run_plan(self.config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        ensure_app_clone(self.config)
        # One story at a time (decision 0093): only the active story, so its worktree
        # branches from a default branch that has the stories it depends on.
        active = active_story(state)
        for story in run_plan.plan.stories:
            current = state["stories"].get(story.key)
            if current is None or current["status"] in _NO_TESTS or story.key != active:
                continue
            spec = StoryTestSpec.from_plan(run_plan.plan, story.key, self.spec_index())
            if not spec.required:
                continue
            worktree = create_worktree(
                run_id,
                story.key,
                self.config,
                summary=story.summary,
                rebuild_round=self.rebuild_round(run_id, story.key, current),
            )
            yield spec, current, worktree

    def rebuild_round(self, run_id: str, story_key: str, story: StoryState) -> int | None:
        """The story's rebuild round still being built (decision 0137), else ``None``.

        A rebuilt story's tests, fix, and pull request go on a new ``-r<n>`` branch from
        the default branch. Once the round's pull request is merged the round is over, so
        a later no-go reopen (decision 0091), which plans no round, never picks it again
        (``factory.release.rebuild.current_round``).
        """
        from factory.release.rebuild import current_round

        found = current_round(self.config, run_id, story_key)
        return found.number if found is not None else None

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.config.workspace_root.resolve()).as_posix()


def _record_story_escalation(
    session_factory: sessionmaker[Session],
    request: EscalationRequest,
    story_id: uuid.UUID | None,
) -> tuple[bool, EscalationStatusValue]:
    """Write a story-level escalation row once and mark the story row escalated.

    Returns whether the row is new, and the row's status.
    """
    from factory.db.models import Escalation, EscalationKind, EscalationStatus, StoryStatus
    from factory.db.models import Story as StoryRow

    row_id = uuid.UUID(request.escalation_id)
    # A session's question (decision 0135) keeps its cited IDs and options on the row.
    asked = request.question_id is not None
    ids = request.details.get("ids") if asked else None
    options = request.details.get("options") if asked else None
    with session_factory() as session, session.begin():
        found = session.get(Escalation, row_id)
        if found is not None:
            return False, found.status.value
        if story_id is not None:
            story = session.get(StoryRow, story_id)
            if story is not None:
                story.status = StoryStatus.ESCALATED
        session.add(
            Escalation(
                id=row_id,
                run_id=uuid.UUID(request.run_id),
                story_id=story_id,
                task_id=None,
                kind=EscalationKind.ESCALATION,
                stop_code=request.code,
                status=EscalationStatus.OPEN,
                ids=[str(i) for i in ids] if isinstance(ids, list) else [],
                question=request.reason,
                options=[str(o) for o in options] if isinstance(options, list) else [],
            )
        )
    return True, EscalationStatus.OPEN.value


def make_write_tests_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    tracing: Tracing | None = None,
) -> Node:
    """Stage 4's test writer alone: one session per story writes its tests (decision 0061).

    The stories come from the run plan stage 3 saved (``read_run_plan``), in plan order;
    a story whose state is ``escalated`` or ``done`` is skipped. For each other story the
    node makes the story worktree (``create_worktree``, repeat-safe) and runs
    :func:`~factory.agents.test_writer.write_story_tests` round 1 with
    ``runner_for(story_key, worktree)``. Each story's state gets ``test_files`` (the paths
    written) and ``tests_result`` (the result file). A rerun reuses the saved results.
    The full stage-4 node, with the review, is :func:`make_review_tests_node`.

    ``on_record`` defaults to ``database_record_sink(session_factory)`` (§7.8);
    ``on_event(story_key)`` gives the story's event sink (default: ``events`` rows for
    the story through ``database_event_sink``).
    """
    from factory.agents.test_writer import result_path, write_story_tests

    setup = _StorySetup(config, session_factory, index, on_record, on_event)

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage tests", run_id)
        stories: dict[str, StoryState] = {}
        for spec, current, worktree in setup.stories(state):
            outcome = write_story_tests(
                spec,
                config=config,
                index=setup.spec_index(),
                run_id=run_id,
                worktree=worktree,
                runner=runner_for(spec.key, worktree),
                on_record=setup.record_sink,
                on_cost=on_cost,
                on_event=setup.story_events(run_id, spec.key),
                tracing=tracing,
            )
            stories[spec.key] = {
                **current,
                "test_files": list(outcome.files),
                "tests_result": setup.rel(result_path(config, run_id, spec.key, outcome.attempt)),
            }
        return {"stage": "tests", "stories": stories}

    node.__name__ = "tests"
    node.__qualname__ = "tests"
    return node


def make_review_tests_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    lock_tests: Callable[[str, Path], Path | None] | None = None,
    tracing: Tracing | None = None,
) -> Node:
    """The stage-4 node: each story's tests are written, reviewed, approved, and locked.

    Decisions 0062 (review) and 0063 (lock).

    For each story (as :func:`make_write_tests_node` picks them) the node walks
    :func:`~factory.agents.test_reviewer.run_story_tests` with one
    ``runner_for(story_key, worktree)``: write, review in a fresh read-only session,
    rewrite once on a rejection, and escalate on a second.

    - Approved: the story's state gets ``tests_status: approved``, then ``lock_tests(story,
      worktree)`` runs on every run, so it must be repeat-safe. The default is
      :func:`~factory.checks.test_lock.lock_story_tests` with the story's event sink; a
      returned lock file goes into the state as ``tests_lock`` (relative to
      ``workspace_root``) with ``tests_status: locked``.
    - Escalated: one open ``escalations`` row for the story (ID
      ``tests_escalation_id(run, story)``), the story row and state ``escalated``, a
      ``tests_escalated`` event when the row is new, then ``on_escalation(request)`` on
      every run (the issue flow's seam, which is repeat-safe).

    Each story's state also gets ``test_files``, ``tests_result``, and ``tests_review`` (the
    last verdict file). A rerun walks the same chain from the saved files.
    """
    from factory.agents.test_reviewer import (
        TESTS_ESCALATED_EVENT,
        result_path,
        run_story_tests,
    )
    from factory.agents.test_writer import format_before_lock
    from factory.agents.test_writer import result_path as written_path
    from factory.checks.test_lock import lock_story_tests, read_test_lock

    setup = _StorySetup(config, session_factory, index, on_record, on_event)

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage tests", run_id)
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        for spec, current, worktree in setup.stories(state):
            events = setup.story_events(run_id, spec.key)
            outcome = run_story_tests(
                spec,
                config=config,
                index=setup.spec_index(),
                run_id=run_id,
                worktree=worktree,
                runner=runner_for(spec.key, worktree),
                on_record=setup.record_sink,
                on_cost=on_cost,
                on_event=events,
                tracing=tracing,
            )
            written = outcome.written
            story_state: StoryState = {
                **current,
                "test_files": list(written.files),
                "tests_result": setup.rel(written_path(config, run_id, spec.key, written.attempt)),
                "tests_status": outcome.status,
            }
            if outcome.reviews:
                last = outcome.reviews[-1]
                story_state["tests_review"] = setup.rel(
                    result_path(config, run_id, spec.key, last.attempt)
                )
            request = outcome.escalation
            if request is not None:
                story_state["status"] = "escalated"
                new, row_status = _record_story_escalation(
                    session_factory, request, setup.story_id(run_id, spec.key)
                )
                if new:
                    events(
                        TESTS_ESCALATED_EVENT,
                        f"{spec.key}: stage 4 escalated {request.code.value}: {request.reason}",
                        {"escalation_id": request.escalation_id, "stop_code": request.code.value},
                    )
                escalations[request.escalation_id] = {
                    "id": request.escalation_id,
                    "kind": "escalation",
                    "status": row_status,
                    "stop_code": request.code.value,
                }
                if on_escalation is not None:
                    on_escalation(request)
            else:
                if lock_tests is not None:
                    locked = lock_tests(spec.key, worktree)
                else:
                    if read_test_lock(config, run_id, spec.key) is None:
                        format_before_lock(config, worktree, spec.key, emit=events)
                    locked = lock_story_tests(
                        spec.key, worktree, config=config, run_id=run_id, on_event=events
                    )
                if locked is not None:
                    story_state["tests_lock"] = setup.rel(locked)
                    story_state["tests_status"] = "locked"
            stories[spec.key] = story_state
        update: StageUpdate = {"stage": "tests", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "tests"
    node.__qualname__ = "tests"
    return node


# --- stage 6: code review (E3-S5-T1) -----------------------------------------------------


def all_tasks_done(state: RunState, story_key: str) -> bool:
    """Whether the story has tasks and every one of them is ``done`` in the run state."""
    keys = state["stories"][story_key]["task_keys"]
    return bool(keys) and all(
        key in state["tasks"] and state["tasks"][key]["status"] == "done" for key in keys
    )


def _escalate_story(
    session_factory: sessionmaker[Session],
    request: EscalationRequest,
    story_id: uuid.UUID | None,
    events: EventSink,
    kind: str,
    what: str,
    data: dict[str, Any],
    on_escalation: Callable[[EscalationRequest], None] | None,
) -> EscalationRef:
    """Stage 6's story escalation: the row once, ``kind`` when it is new, then
    ``on_escalation(request)`` on every run. Returns the state's reference."""
    new, row_status = _record_story_escalation(session_factory, request, story_id)
    if new:
        events(
            kind,
            f"{what} {request.code.value}: {request.reason}",
            {"escalation_id": request.escalation_id, "stop_code": request.code.value, **data},
        )
    if on_escalation is not None:
        on_escalation(request)
    return {
        "id": request.escalation_id,
        "kind": "escalation",
        "status": row_status,
        "stop_code": request.code.value,
    }


def make_review_code_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    ready: Callable[[RunState, str], bool] = all_tasks_done,
    tracing: Tracing | None = None,
) -> Node:
    """Stage 6's code review: a fresh reviewer session reads each story's pull request.

    Decision 0068. The stories come from the run plan (``read_run_plan``), in plan order;
    a story is reviewed when its state is not ``escalated`` or ``done`` and
    ``ready(state, story_key)`` holds (default :func:`all_tasks_done`). For each one the
    node runs :func:`~factory.agents.code_reviewer.review_story_code` on the round for the
    worktree's ``HEAD`` (:func:`~factory.agents.code_reviewer.review_round_for`), with
    ``runner_for(story_key, worktree)``.

    The story's state gets ``review_round``, ``code_review`` (the round file, relative to
    ``workspace_root``), and ``review_status``, which routes the story
    (:func:`~factory.agents.code_reviewer.next_code_step`): ``clean`` → merge (E3-S7-T2),
    ``changes_requested`` → a fix round (E3-S5-T2), ``escalated`` → one open story-level
    ``escalations`` row (ID ``code_review_escalation_id(run, story, round)``), the story
    row and state ``escalated``, a ``code_review_escalated`` event when the row is new,
    then ``on_escalation(request)`` on every run (the issue flow's seam, repeat-safe).

    ``on_record`` defaults to ``database_record_sink(session_factory)`` (§7.8);
    ``on_event(story_key)`` gives the story's event sink (default: ``events`` rows).
    """
    from factory.agents.code_reviewer import (
        CODE_REVIEW_ESCALATED_EVENT,
        escalation_for,
        review_round_for,
        review_story_code,
        round_path,
    )
    from factory.agents.test_writer import StoryTestSpec
    from factory.graph.worktree import ensure_app_clone, head_commit
    from factory.jira.importer import read_run_plan
    from factory.release.rebuild import story_worktree

    setup = _StorySetup(config, session_factory, index, on_record, on_event)

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage verify_merge", run_id)
        run_plan = read_run_plan(config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        for story in run_plan.plan.stories:
            current = state["stories"].get(story.key)
            if current is None or current["status"] in _NO_TESTS or not ready(state, story.key):
                continue
            ensure_app_clone(config)
            worktree = story_worktree(config, run_id, story.key, summary=story.summary)
            spec = StoryTestSpec.from_plan(run_plan.plan, story.key, setup.spec_index())
            round_no = review_round_for(config, run_id, story.key, head_commit(worktree))
            events = setup.story_events(run_id, story.key)
            review = review_story_code(
                spec,
                config=config,
                index=setup.spec_index(),
                run_id=run_id,
                worktree=worktree,
                runner=runner_for(story.key, worktree),
                round_no=round_no,
                on_record=setup.record_sink,
                on_cost=on_cost,
                on_event=events,
                tracing=tracing,
            )
            story_state: StoryState = {
                **current,
                "review_round": review.round,
                "review_status": review.status,
                "code_review": setup.rel(round_path(config, run_id, story.key, review.round)),
            }
            request = escalation_for(review, run_id)
            if request is not None:
                story_state["status"] = "escalated"
                escalations[request.escalation_id] = _escalate_story(
                    session_factory,
                    request,
                    setup.story_id(run_id, story.key),
                    events,
                    CODE_REVIEW_ESCALATED_EVENT,
                    f"{story.key}: code review escalated",
                    {"round": review.round},
                    on_escalation,
                )
            stories[story.key] = story_state
        update: StageUpdate = {"stage": "verify_merge", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "verify_merge"
    node.__qualname__ = "verify_merge"
    return node


# --- stage 6: fix rounds (E3-S5-T2) -------------------------------------------------------


def make_fix_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    tracing: Tracing | None = None,
) -> Node:
    """Stage 6's fix round: one fix session answers each story's latest review findings.

    Decision 0069. A story gets a fix round when its state is not ``escalated`` or
    ``done`` and its latest code review (``StoryState.review_round``) ended
    ``changes_requested``. The node runs :func:`~factory.agents.fixer.fix_story_code`
    with ``runner_for(story_key, worktree)``; a rerun reuses the saved round.

    The story's state gets ``fix_round``, ``fix_status``, and ``code_fix`` (the round
    file). ``committed``: the fix moved ``HEAD``, so the next review node run reviews it
    as a new round (:func:`make_verify_code_node` does that at once). ``escalated`` (the
    fix-round cap, failed sessions, or a policy stop): as the review node, one open
    story-level ``escalations`` row (``fix_escalation_id(run, story, fix_round)``), the
    story row and state ``escalated``, a ``code_fix_escalated`` event when the row is new,
    then ``on_escalation(request)`` on every run.
    """
    from factory.agents.code_reviewer import read_round
    from factory.agents.fixer import (
        FIX_ESCALATED_EVENT,
        escalation_for,
        fix_story_code,
        round_path,
    )
    from factory.agents.test_writer import StoryTestSpec
    from factory.graph.worktree import ensure_app_clone
    from factory.jira.importer import read_run_plan
    from factory.release.rebuild import story_worktree

    setup = _StorySetup(config, session_factory, index, on_record, on_event)

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage verify_merge (fix)", run_id)
        run_plan = read_run_plan(config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        for story in run_plan.plan.stories:
            current = state["stories"].get(story.key)
            if (
                current is None
                or current["status"] in _NO_TESTS
                or current.get("review_status") != "changes_requested"
                or "review_round" not in current
            ):
                continue
            review = read_round(config, run_id, story.key, current["review_round"])
            if review is None or review.status != "changes_requested":
                continue
            ensure_app_clone(config)
            worktree = story_worktree(config, run_id, story.key, summary=story.summary)
            spec = StoryTestSpec.from_plan(run_plan.plan, story.key, setup.spec_index())
            events = setup.story_events(run_id, story.key)
            fix = fix_story_code(
                spec,
                review,
                config=config,
                index=setup.spec_index(),
                run_id=run_id,
                worktree=worktree,
                runner=runner_for(story.key, worktree),
                on_record=setup.record_sink,
                on_cost=on_cost,
                on_event=events,
                tracing=tracing,
            )
            story_state: StoryState = {
                **current,
                "fix_round": fix.fix_round,
                "fix_status": fix.status,
                "code_fix": setup.rel(round_path(config, run_id, story.key, fix.fix_round)),
            }
            request = escalation_for(fix, run_id)
            if request is not None:
                story_state["status"] = "escalated"
                escalations[request.escalation_id] = _escalate_story(
                    session_factory,
                    request,
                    setup.story_id(run_id, story.key),
                    events,
                    FIX_ESCALATED_EVENT,
                    f"{story.key}: fix round {fix.fix_round} escalated",
                    {"fix_round": fix.fix_round, "review_round": fix.review_round},
                    on_escalation,
                )
            stories[story.key] = story_state
        update: StageUpdate = {"stage": "verify_merge", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "verify_merge"
    node.__qualname__ = "verify_merge"
    return node


def make_verify_code_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    ready: Callable[[RunState, str], bool] = all_tasks_done,
    tracing: Tracing | None = None,
) -> Node:
    """Stage 6's review loop: review, fix, and review again until each story is ``clean``
    or ``escalated`` (decisions 0068, 0069).

    Each pass runs :func:`make_review_code_node`, then :func:`make_fix_node` for the
    stories whose review asked for changes; a committed fix routes the story back to
    review. The fix-round cap ends the loop: after ``limits.attempts_per_check``
    committed fix rounds, a review that still has important findings escalates the story
    (``STUCK-RETRY-LIMIT``). Both nodes are repeat-safe, so this one is too. The update
    holds every story the passes changed.
    """
    review = make_review_code_node(
        config,
        session_factory,
        runner_for,
        index=index,
        on_record=on_record,
        on_cost=on_cost,
        on_event=on_event,
        on_escalation=on_escalation,
        ready=ready,
        tracing=tracing,
    )
    fix = make_fix_node(
        config,
        session_factory,
        runner_for,
        index=index,
        on_record=on_record,
        on_cost=on_cost,
        on_event=on_event,
        on_escalation=on_escalation,
        tracing=tracing,
    )
    passes = config.limits.attempts_per_check + 2

    def node(state: RunState) -> StageUpdate:
        current = state
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        for _ in range(passes):
            reviewed = review(current)
            current = _apply(current, reviewed, stories, escalations)
            wanting = [
                key
                for key, story in reviewed.get("stories", {}).items()
                if story.get("review_status") == "changes_requested"
                and story["status"] != "escalated"
            ]
            if not wanting:
                break
            fixed = fix(current)
            current = _apply(current, fixed, stories, escalations)
            changed = fixed.get("stories", {})
            if not any(
                k in changed and changed[k].get("fix_status") == "committed" for k in wanting
            ):
                break
        update: StageUpdate = {"stage": "verify_merge", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "verify_merge"
    node.__qualname__ = "verify_merge"
    return node


# --- stage 6: pull request, merge, cleanup (E3-S7-T2) ------------------------------------

#: Event kind of a story whose merge gate failed or whose branch conflicts.
MERGE_ESCALATED_EVENT = "story_merge_escalated"


def merge_escalation_id(run_id: str, story_key: str, head: str) -> str:
    """The ID of the escalation a blocked merge of ``head`` gives (once per head)."""
    from factory.escalation.stop_codes import ESCALATION_NAMESPACE

    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{story_key}/merge/{head}"))


def story_test_runs(
    config: FactoryConfig, *, executor: Any = None
) -> Callable[[str, str, Path], list[dict[str, Any]]]:
    """The merge gate's test runs: every task of the story, run on the worktree's ``HEAD``
    in the builder container (``run_task_tests``, label ``merge-<head12>``), then the
    whole suite once when ``test_runner.suite_command`` is set (decision 0129)."""
    from factory.graph.worktree import pack_sha
    from factory.jira.importer import read_run_plan
    from factory.rpi.test_runner import run_suite_tests, run_task_tests

    def runs(run_id: str, story_key: str, worktree: Path) -> list[dict[str, Any]]:
        from factory.graph.worktree import head_commit

        run_plan = read_run_plan(config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        snapshot = config.pack_snapshot_dir(pack_sha(config.pack_path))
        label = f"merge-{head_commit(worktree)[:12]}"
        done = [
            run_task_tests(
                task,
                config,
                run_id=run_id,
                worktree=worktree,
                pack_snapshot=snapshot,
                label=label,
                executor=executor,
            ).to_json()
            for task in run_plan.story_tasks(story_key)
        ]
        suite = run_suite_tests(
            config,
            run_id=run_id,
            story_key=story_key,
            worktree=worktree,
            pack_snapshot=snapshot,
            label=label,
            executor=executor,
        )
        return done if suite is None else [*done, suite]

    return runs


def _mark_story_done(session_factory: sessionmaker[Session], story_id: uuid.UUID | None) -> None:
    from factory.db.models import Story as StoryRow
    from factory.db.models import StoryStatus

    if story_id is None:
        return
    with session_factory() as session, session.begin():
        row = session.get(StoryRow, story_id)
        if row is not None:
            row.status = StoryStatus.DONE


def make_merge_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    *,
    test_runs: Callable[[str, str, Path], list[dict[str, Any]]] | None = None,
    executor: Any = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    repo: Any = None,
    push: Any = None,
) -> Node:
    """Stage 6's end of a story: progress file, pull request, merge, worktree cleanup.

    Decision 0075. A story is merged when its state is not ``escalated`` or ``done`` and
    its latest code review is ``clean``. For each one, in plan order:

    1. render its handoff records (:mod:`factory.records.render`) and commit the progress
       file on the story branch;
    2. :func:`~factory.release.pr.create_story_pr`; ``story_pr_opened`` (with
       ``pull_request``) the first time the state has no ``pr_url``;
    3. ``test_runs(run_id, story_key, worktree)`` (default :func:`story_test_runs` with
       ``executor``) and :func:`~factory.release.pr.merge_pr`;
    4. merged: ``story_merged``, :func:`~factory.release.pr.cleanup_worktree`, the story
       row and state ``done``; blocked (``STUCK-POLICY``, the gate's problems) or a merge
       conflict (``STUCK-CONFLICT``): one story-level escalation per ``HEAD``
       (:func:`merge_escalation_id`), the story ``escalated``, ``story_merge_escalated``
       when the row is new, then ``on_escalation(request)``.

    A story whose pull request file already says merged only gets steps 4's cleanup and
    ``done`` (a rerun after a crash). ``repo``/``push`` are the live-mode seams of
    :func:`~factory.release.pr.create_story_pr`.
    """
    from factory.db.models import StopCode
    from factory.escalation.stop_codes import EscalationRequest
    from factory.graph.worktree import ensure_app_clone, head_branch, head_commit
    from factory.jira.importer import read_run_plan
    from factory.jira.tracker import STORY_MERGED_EVENT, STORY_PR_OPENED_EVENT
    from factory.records.render import load_story_records, render_story_progress
    from factory.records.render import write_story_progress as write_progress
    from factory.release.pr import (
        MergeConflictError,
        PrSpec,
        cleanup_worktree,
        create_story_pr,
        merge_pr,
        pr_id,
        pr_link,
        read_pr,
    )
    from factory.release.rebuild import current_round, story_worktree

    setup = _StorySetup(config, session_factory, None, None, on_event)
    runs_for = test_runs if test_runs is not None else story_test_runs(config, executor=executor)

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage verify_merge (merge)", run_id)
        run_plan = read_run_plan(config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        for story in run_plan.plan.stories:
            current = state["stories"].get(story.key)
            if (
                current is None
                or current["status"] in _NO_TESTS
                or current.get("review_status") != "clean"
            ):
                continue
            events = setup.story_events(run_id, story.key)
            story_id = setup.story_id(run_id, story.key)
            # A rebuild round's own pull request while the round is open (decision 0137).
            found = current_round(config, run_id, story.key)
            rebuild_round = found.number if found is not None else None
            ident = pr_id(story.key, rebuild_round)
            saved = read_pr(config, run_id, ident)
            if saved is not None and saved.get("merged") is True:
                link = pr_link(config, saved)
                events(
                    STORY_MERGED_EVENT,
                    f"{story.key}: pull request merged",
                    {"pull_request": link, "merge_commit": saved.get("merge_commit")},
                )
                cleanup_worktree(run_id, story.key, config)
                _mark_story_done(session_factory, story_id)
                stories[story.key] = {**current, "status": "done", "pr_url": link}
                continue

            ensure_app_clone(config)
            worktree = story_worktree(config, run_id, story.key, summary=story.summary)
            with session_factory() as session:
                groups = load_story_records(
                    session, run_id, story.key, [t.key for t in run_plan.story_tasks(story.key)]
                )
            write_progress(
                worktree, story.key, render_story_progress(story.key, story.summary, groups)
            )
            spec = PrSpec.from_plan(
                run_plan.full_plan(),
                story.key,
                run_id=run_id,
                branch=head_branch(worktree),
                base=config.app_default_branch,
                rebuild_round=rebuild_round,
            )
            create_story_pr(spec, config, worktree=worktree, repo=repo, push=push)
            link = pr_link(config, read_pr(config, run_id, ident) or {})
            story_state: StoryState = {**current, "pr_url": link}
            if "pr_url" not in current:
                events(
                    STORY_PR_OPENED_EVENT,
                    f"{story.key}: pull request opened",
                    {"pull_request": link, "head": head_commit(worktree)},
                )

            head = head_commit(worktree)
            code: StopCode | None = None
            reason = ""
            details: dict[str, Any] = {"pull_request": link, "head": head}
            try:
                result = merge_pr(
                    story.key,
                    config,
                    run_id=run_id,
                    plan=run_plan.full_plan(),
                    worktree=worktree,
                    test_runs=runs_for(run_id, story.key, worktree),
                    repo=repo,
                    push=push,
                    rebuild_round=rebuild_round,
                )
            except MergeConflictError as exc:
                code, reason = StopCode.CONFLICT, str(exc)
            else:
                if result.status == "blocked":
                    code = StopCode.POLICY
                    reason = "definition of done not met: " + "; ".join(result.problems)
                    details["problems"] = list(result.problems)
            if code is not None:
                request = EscalationRequest(
                    escalation_id=merge_escalation_id(run_id, story.key, head),
                    run_id=run_id,
                    story_key=story.key,
                    task_key="",
                    step="merge",
                    code=code,
                    reason=reason,
                    detector="merge_gate",
                    details=details,
                    question_id=None,
                )
                story_state["status"] = "escalated"
                escalations[request.escalation_id] = _escalate_story(
                    session_factory,
                    request,
                    story_id,
                    events,
                    MERGE_ESCALATED_EVENT,
                    f"{story.key}: merge escalated",
                    {"pull_request": link},
                    on_escalation,
                )
                stories[story.key] = story_state
                continue
            events(
                STORY_MERGED_EVENT,
                f"{story.key}: pull request merged",
                {"pull_request": link, "merge_commit": result.merge_commit},
            )
            cleanup_worktree(run_id, story.key, config)
            _mark_story_done(session_factory, story_id)
            story_state["status"] = "done"
            stories[story.key] = story_state
        update: StageUpdate = {"stage": "verify_merge", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "verify_merge"
    node.__qualname__ = "verify_merge"
    return node


def make_verify_merge_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    runner_for: Callable[[str, Path], AgentRunner],
    *,
    index: SpecIndex | Callable[[], SpecIndex] | None = None,
    on_record: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: Callable[[str], EventSink] | None = None,
    on_escalation: Callable[[EscalationRequest], None] | None = None,
    ready: Callable[[RunState, str], bool] = all_tasks_done,
    tracing: Tracing | None = None,
    test_runs: Callable[[str, str, Path], list[dict[str, Any]]] | None = None,
    executor: Any = None,
    repo: Any = None,
    push: Any = None,
) -> Node:
    """All of stage 6: :func:`make_verify_code_node`'s review loop, then
    :func:`make_merge_node` for the stories it left ``clean``."""
    verify = make_verify_code_node(
        config,
        session_factory,
        runner_for,
        index=index,
        on_record=on_record,
        on_cost=on_cost,
        on_event=on_event,
        on_escalation=on_escalation,
        ready=ready,
        tracing=tracing,
    )
    merge = make_merge_node(
        config,
        session_factory,
        test_runs=test_runs,
        executor=executor,
        on_event=on_event,
        on_escalation=on_escalation,
        repo=repo,
        push=push,
    )

    def node(state: RunState) -> StageUpdate:
        stories: dict[str, StoryState] = {}
        escalations: dict[str, EscalationRef] = {}
        current = _apply(state, verify(state), stories, escalations)
        _apply(current, merge(current), stories, escalations)
        update: StageUpdate = {"stage": "verify_merge", "stories": stories}
        if escalations:
            update["escalations"] = escalations
        return update

    node.__name__ = "verify_merge"
    node.__qualname__ = "verify_merge"
    return node


def _apply(
    state: RunState,
    update: StageUpdate,
    stories: dict[str, StoryState],
    escalations: dict[str, EscalationRef],
) -> RunState:
    """``state`` with ``update``'s stories and escalations merged in by key (as the
    graph's reducers do); both are also collected into ``stories``/``escalations``."""
    stories.update(update.get("stories", {}))
    escalations.update(update.get("escalations", {}))
    return {
        **state,
        "stories": {**state["stories"], **update.get("stories", {})},
        "escalations": {**state["escalations"], **update.get("escalations", {})},
    }
