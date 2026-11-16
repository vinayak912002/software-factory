"""Graph nodes for the eleven stages of one cycle (brief §3).

Most nodes here are stubs: they log their entry and record the stage they entered, and
change nothing else. Later tasks replace each stub with the real stage; the real stage-3
node is :func:`make_import_plan_node` (E3-S1-T1). Each node must stay safe to repeat,
because LangGraph reruns an interrupted node from its start (brief §7.1).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NotRequired, Protocol, TypedDict

from factory.graph.state import (
    STAGES,
    EscalationRef,
    RunState,
    RunStatusValue,
    Stage,
    StoryState,
    TaskState,
)

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.orm import Session, sessionmaker

    from factory.agents.runner import AgentRunner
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
        except PlanImportError as error:
            emit(
                PLAN_IMPORT_FAILED_EVENT,
                f"the Jira plan cannot be imported: {len(error.problems)} problem(s)",
                {"problems": error.problems},
            )
            return {"stage": "jira_import", "status": "failed"}

        commit = commit_plan_to_app(run_plan, config, run_id)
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
                    "task_keys": [t.key for t in run_plan.plan.tasks_of(story.key)],
                }
            for task in run_plan.plan.tasks:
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


# --- stage 4: tests (E3-S2-T1: the test writer) -------------------------------------------

#: Story statuses whose tests stage 4 does not write.
_NO_TESTS: frozenset[str] = frozenset({"escalated", "done"})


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
    """The stage-4 node's test writer: one session per story writes its tests (decision 0061).

    The stories come from the run plan stage 3 saved (``read_run_plan``), in plan order;
    a story whose state is ``escalated`` or ``done`` is skipped. For each other story the
    node makes the story worktree (``create_worktree``, repeat-safe) and runs
    :func:`~factory.agents.test_writer.write_story_tests` round 1 with
    ``runner_for(story_key, worktree)``. Each story's state gets ``test_files`` (the paths
    written) and ``tests_result`` (the result file). A rerun reuses the saved results.

    ``on_record`` defaults to ``database_record_sink(session_factory)`` (§7.8);
    ``on_event(story_key)`` gives the story's event sink (default: ``events`` rows for
    the story through ``database_event_sink``).
    """
    from sqlalchemy import select

    from factory.agents.test_writer import StoryTestSpec, result_path, write_story_tests
    from factory.db.models import Story as StoryRow
    from factory.graph.worktree import create_worktree, ensure_app_clone
    from factory.jira.importer import read_run_plan
    from factory.observability.events import EventContext, database_event_sink
    from factory.records.sink import database_record_sink
    from factory.spec import build_spec_index

    record_sink = on_record if on_record is not None else database_record_sink(session_factory)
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

    def story_events(run_id: str, story_key: str) -> EventSink:
        if on_event is not None:
            return on_event(story_key)
        run_uuid = uuid.UUID(run_id)
        with session_factory() as session:
            story_id = session.scalar(
                select(StoryRow.id).where(
                    StoryRow.run_id == run_uuid, StoryRow.jira_key == story_key
                )
            )
        return database_event_sink(session_factory, EventContext(run_uuid, story_id))

    def node(state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        logger.info("run %s: entering stage tests", run_id)
        run_plan = read_run_plan(config, run_id)
        if run_plan is None:
            raise RuntimeError(f"run {run_id} has no plan.json; stage 3 writes it")
        stories: dict[str, StoryState] = {}
        ensure_app_clone(config)
        for story in run_plan.plan.stories:
            current = state["stories"].get(story.key)
            if current is None or current["status"] in _NO_TESTS:
                continue
            spec = StoryTestSpec.from_plan(run_plan.plan, story.key, spec_index())
            if not spec.required:
                continue
            worktree = create_worktree(run_id, story.key, config, summary=story.summary)
            outcome = write_story_tests(
                spec,
                config=config,
                index=spec_index(),
                run_id=run_id,
                worktree=worktree,
                runner=runner_for(story.key, worktree),
                on_record=record_sink,
                on_cost=on_cost,
                on_event=story_events(run_id, story.key),
                tracing=tracing,
            )
            stories[story.key] = {
                **current,
                "test_files": list(outcome.files),
                "tests_result": result_path(config, run_id, story.key, outcome.attempt)
                .resolve()
                .relative_to(config.workspace_root.resolve())
                .as_posix(),
            }
        return {"stage": "tests", "stories": stories}

    node.__name__ = "tests"
    node.__qualname__ = "tests"
    return node
