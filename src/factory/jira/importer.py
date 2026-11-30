"""Stage 3: import the Jira plan into the run (brief §3, §7.4, §7.14; decision 0060).

:func:`import_plan` loads the recording (E0-S7-T1), runs the plan checks (E0-S7-T2), and
returns a :class:`RunPlan`: the Jira plan, the recording's hash, and the pack-drift
findings. The import then:

1. writes the run plan to ``<workspace_root>/runs/<run-id>/plan/plan.json``
   (:func:`write_run_plan`);
2. renders it to ``plan/plan.md`` in the app clone and commits only that file
   (:func:`render_plan_markdown`, :func:`commit_plan_to_app`); nothing is pushed;
3. creates one ``stories`` row per story and one ``tasks`` row per task, with Jira keys,
   risk, layer, files, test IDs, linked IDs, dependencies, and checklist items
   (:func:`persist_plan`), and sets ``runs.jira_file_hash``;
4. opens one ``STUCK-MISSING-INFO`` escalation per drifted task and per AC that no task
   covers (:func:`drift_escalations`, :func:`record_drift_escalations`). A drifted task
   starts ``escalated``; every other task stays ``pending``.

Every step is repeat-safe. A ``plan.json`` already written for the run with the same
recording hash is reused as it is, without loading or checking the recording again. A
different hash raises :class:`JiraPlanChangedError`: a run's plan never changes under it.

Jira text is data. It is copied into JSON and Markdown and never followed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory.checks.plan_checks import (
    STUCK_MISSING_INFO,
    DriftFinding,
    check_plan,
    codebase_roots,
)
from factory.config import FactoryConfig
from factory.db.models import (
    Escalation,
    EscalationKind,
    EscalationStatus,
    Risk,
    Run,
    StopCode,
    StoryStatus,
    TaskStatus,
)
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.stop_codes import ESCALATION_NAMESPACE, EscalationRequest
from factory.jira.plan_loader import (
    ChecklistItem,
    Epic,
    JiraPlan,
    JiraPlanError,
    Story,
    Task,
    TestId,
    load_plan_from_recording,
)
from factory.spec import SpecIndex, SpecLookupError, parse_pack

RUN_PLAN_FORMAT: Final = "factory-run-plan/1"
PLAN_FILE: Final = "plan.json"
#: The rendered plan's path in the app repository (brief §7.13: the app repo holds ``plan/``).
APP_PLAN_PATH: Final = "plan/plan.md"
#: The step name escalations from the import carry.
IMPORT_STEP: Final = "jira_import"
DRIFT_DETECTOR: Final = "drift"


class PlanImportError(Exception):
    """The plan cannot be imported: it does not load, or it fails the plan checks."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems) or "the Jira plan cannot be imported")


class JiraPlanChangedError(Exception):
    """The recording's hash differs from the one this run imported (brief §7.14)."""

    def __init__(self, run_id: str, imported: str, now: str) -> None:
        self.run_id, self.imported, self.now = run_id, imported, now
        super().__init__(
            f"run {run_id} imported the Jira plan with hash {imported}, but the recording "
            f"now hashes to {now}; restore the recording or start a new run"
        )


# --- the run plan ----------------------------------------------------------------------


@dataclass(frozen=True)
class RunPlan:
    """The Jira plan of one run, the recording's hash, and the plan's drift findings."""

    project_key: str
    jira_file_hash: str
    plan: JiraPlan
    findings: tuple[DriftFinding, ...] = ()
    rebuild: tuple[Task, ...] = ()
    """Rebuild rounds' fix tasks (``<story>-R<n>``, decision 0137), in the order they
    were added. They have no Jira issue: ``plan`` stays the recording's plan."""

    def story_tasks(self, story_key: str) -> tuple[Task, ...]:
        """The story's Jira tasks in plan order, then its rebuild tasks."""
        return (
            *self.plan.tasks_of(story_key),
            *(t for t in self.rebuild if t.story_key == story_key),
        )

    def full_plan(self) -> JiraPlan:
        """The Jira plan with the rebuild tasks after its own tasks (merge gate, evidence)."""
        if not self.rebuild:
            return self.plan
        return replace(self.plan, tasks=(*self.plan.tasks, *self.rebuild))

    def with_rebuild_task(self, task: Task) -> RunPlan:
        """This plan with ``task`` in ``rebuild``; the same plan when it is there already."""
        if any(t.key == task.key for t in self.rebuild):
            return self
        return replace(self, rebuild=(*self.rebuild, task))

    def drifted_tasks(self) -> dict[str, tuple[DriftFinding, ...]]:
        """Task key → the findings that name the task or one of its ACs, in plan order."""
        out: dict[str, tuple[DriftFinding, ...]] = {}
        for task in self.plan.tasks:
            subjects = {task.key, *task.ac_ids}
            mine = tuple(f for f in self.findings if f.subject in subjects)
            if mine:
                out[task.key] = mine
        return out

    def uncovered_acs(self) -> tuple[DriftFinding, ...]:
        """Findings for pack ACs that no task covers: they name no task."""
        named = {f for found in self.drifted_tasks().values() for f in found}
        return tuple(f for f in self.findings if f not in named)

    def to_json(self) -> dict[str, Any]:
        plan = self.plan
        return {
            "format": RUN_PLAN_FORMAT,
            "project_key": self.project_key,
            "jira_file_hash": self.jira_file_hash,
            "epics": [{"key": e.key, "id": e.id, "summary": e.summary} for e in plan.epics],
            "stories": [
                {
                    "key": s.key,
                    "id": s.id,
                    "summary": s.summary,
                    "epic_key": s.epic_key,
                    "task_keys": [t.key for t in plan.tasks_of(s.key)],
                }
                for s in plan.stories
            ],
            "tasks": [_task_json(t) for t in plan.tasks],
            "drift": [
                {"stop_code": f.stop_code, "subject": f.subject, "message": f.message}
                for f in self.findings
            ],
            "rebuild": [_task_json(t) for t in self.rebuild],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> RunPlan:
        if data.get("format") != RUN_PLAN_FORMAT:
            raise ValueError(f"not a run plan: format {data.get('format')!r}")
        plan = JiraPlan(
            epics=tuple(Epic(e["key"], e["id"], e["summary"]) for e in data["epics"]),
            stories=tuple(
                Story(s["key"], s["id"], s["summary"], s["epic_key"]) for s in data["stories"]
            ),
            tasks=tuple(_task_from_json(t) for t in data["tasks"]),
        )
        findings = tuple(
            DriftFinding(f["stop_code"], f["subject"], f["message"]) for f in data["drift"]
        )
        rebuild = tuple(_task_from_json(t) for t in data.get("rebuild", []))
        return cls(str(data["project_key"]), str(data["jira_file_hash"]), plan, findings, rebuild)


def _task_json(task: Task) -> dict[str, Any]:
    return {
        "key": task.key,
        "id": task.id,
        "summary": task.summary,
        "story_key": task.story_key,
        "layer": task.layer,
        "risk": task.risk,
        "files": list(task.files),
        "ac_ids": list(task.ac_ids),
        "br_ids": list(task.br_ids),
        "test_ids": [str(t) for t in task.test_ids],
        "depends_on": list(task.depends_on),
        "checklist": [c.text for c in task.checklist],
    }


def _test_id(tag: str) -> TestId:
    ac_id, _, slice_ = tag.removeprefix("@").partition(":")
    return TestId(ac_id, slice_ or None)


def _task_from_json(data: Mapping[str, Any]) -> Task:
    return Task(
        key=data["key"],
        id=data["id"],
        summary=data["summary"],
        story_key=data["story_key"],
        layer=data["layer"],
        risk=data["risk"],
        files=tuple(data["files"]),
        ac_ids=tuple(data["ac_ids"]),
        br_ids=tuple(data["br_ids"]),
        test_ids=tuple(_test_id(t) for t in data["test_ids"]),
        depends_on=tuple(data["depends_on"]),
        checklist=tuple(ChecklistItem(c) for c in data["checklist"]),
    )


# --- load and check --------------------------------------------------------------------


def recording_hash(recording_dir: Path) -> str:
    """SHA-256 of every file in the recording folder, by relative path then content.

    Each file adds ``<posix path>\\0<sha256 of its bytes>\\n``, in path order, so a
    changed, added, removed, or renamed file changes the hash.
    """
    root = Path(recording_dir)
    if not root.is_dir():
        raise PlanImportError([f"Jira recording folder {root} does not exist"])
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        digest.update(f"{rel}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return digest.hexdigest()


def import_plan(recording_dir: Path, index: SpecIndex, config: FactoryConfig) -> RunPlan:
    """Load the recording in ``recording_dir`` and run the §7.4 plan checks on it.

    Raises :class:`PlanImportError` when the plan does not load or fails a check. Drift
    findings do not fail the import; they come back on the :class:`RunPlan`.
    """
    jira = config.jira.model_copy(update={"recording_dir": Path(recording_dir)})
    file_hash = recording_hash(jira.recording_dir)
    try:
        plan = load_plan_from_recording(jira)
    except JiraPlanError as error:
        raise PlanImportError([f"Jira plan: {p}" for p in error.problems]) from error
    roots = codebase_roots(parse_pack(config.pack_path))
    result = check_plan(plan, index, roots, config.plan_checks.allowed_root_files)
    if not result.ready:
        raise PlanImportError(result.problems)
    # The hash is taken before loading; a recording changed while loading fails the rerun.
    return RunPlan(jira.project_key, file_hash, plan, result.findings)


# --- files -----------------------------------------------------------------------------


def plan_path(config: FactoryConfig, run_id: str) -> Path:
    """``<workspace_root>/runs/<run-id>/plan/plan.json``."""
    return config.runs_dir(run_id) / "plan" / PLAN_FILE


def read_run_plan(config: FactoryConfig, run_id: str) -> RunPlan | None:
    """The run plan already written for ``run_id``, or ``None``."""
    path = plan_path(config, run_id)
    if not path.is_file():
        return None
    return RunPlan.from_json(json.loads(path.read_text(encoding="utf-8")))


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)


def write_run_plan(run_plan: RunPlan, config: FactoryConfig, run_id: str) -> Path:
    """Write ``plan.json`` atomically (LF line ends, UTF-8); returns its path."""
    path = plan_path(config, run_id)
    text = json.dumps(run_plan.to_json(), indent=2, ensure_ascii=False) + "\n"
    _write_atomic(path, text.encode("utf-8"))
    return path


def _cell(text: str) -> str:
    """One Markdown table cell: no line breaks, pipes escaped."""
    return " ".join(text.split()).replace("|", "\\|")


def _list(items: Sequence[str]) -> str:
    return ", ".join(_cell(i) for i in items) if items else "-"


def render_plan_markdown(run_plan: RunPlan, run_id: str) -> str:
    """The run plan as Markdown for the app repository's ``plan/plan.md``."""
    plan = run_plan.plan
    lines = [
        "# Run plan",
        "",
        f"Imported from Jira project {_cell(run_plan.project_key)} for run `{run_id}`.",
        f"Recording SHA-256: `{run_plan.jira_file_hash}`.",
        "",
        "The plan comes from Jira (brief §7.14). Edit it in Jira, not here.",
    ]
    for epic in plan.epics:
        lines += ["", f"## {epic.key}: {_cell(epic.summary)}"]
        for story in plan.stories_of(epic.key):
            lines += ["", f"### {story.key}: {_cell(story.summary)}", ""]
            lines += [
                "| Task | Summary | Layer | Risk | Depends on | ACs | BRs | Tests | Files |",
                "|---|---|---|---|---|---|---|---|---|",
            ]
            tasks = plan.tasks_of(story.key)
            for task in tasks:
                cells = [
                    task.key,
                    _cell(task.summary),
                    _cell(task.layer or "-"),
                    _cell(task.risk or "-"),
                    _list(task.depends_on),
                    _list(task.ac_ids),
                    _list(task.br_ids),
                    _list([str(t) for t in task.test_ids]),
                    _list(task.files),
                ]
                lines.append("| " + " | ".join(cells) + " |")
            for task in tasks:
                lines += ["", f"Checklist for {task.key}:", ""]
                lines += [f"- {_cell(item.text)}" for item in task.checklist]
    if run_plan.findings:
        lines += ["", "## Escalated by pack drift", ""]
        lines += [f"- {_cell(str(f))}" for f in run_plan.findings]
    return "\n".join(lines) + "\n"


#: The subject of a run's plan commit; group 1 is the run ID (``commit_plan_to_app``).
_PLAN_SUBJECT = re.compile(r"^Plan: import Jira project \S+ for run (\S+) \(")


def other_runs_in_history(subjects: Sequence[str], run_id: str) -> list[str]:
    """Run IDs other than ``run_id`` whose plan commit is among ``subjects`` (decision 0116).

    FT-01 run 7 cloned an app repo whose ``main`` held run 6's merged code and built on
    it. Its own plan commit, made on a rerun, is not counted.
    """
    found: list[str] = []
    for subject in subjects:
        match = _PLAN_SUBJECT.match(subject)
        if match and match.group(1) != run_id and match.group(1) not in found:
            found.append(match.group(1))
    return found


def commit_plan_to_app(run_plan: RunPlan, config: FactoryConfig, run_id: str) -> str | None:
    """Write ``plan/plan.md`` in the app clone and commit only it; nothing is pushed.

    Returns the new commit's SHA, or ``None`` when the file is already committed as it is.
    """
    from factory.graph.worktree import commit_file, commit_subjects, ensure_app_clone

    app = ensure_app_clone(config)
    others = other_runs_in_history(commit_subjects(app), run_id)
    if others:
        raise PlanImportError(
            [
                f"the app repo's {config.app_default_branch} already holds run "
                f"{', '.join(others)}'s plan commit; a run must start from an app repo "
                "no other run has built in (decision 0116)"
            ]
        )
    _write_atomic(app / APP_PLAN_PATH, render_plan_markdown(run_plan, run_id).encode("utf-8"))
    message = (
        f"Plan: import Jira project {run_plan.project_key} for run {run_id} "
        f"({run_plan.jira_file_hash[:12]})"
    )
    return commit_file(app, APP_PLAN_PATH, message)


# --- database --------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanRows:
    """The run's story and task rows, by Jira key."""

    stories: dict[str, StoryRow]
    tasks: dict[str, TaskRow]


def persist_plan(run_plan: RunPlan, run: Run, session: Session) -> PlanRows:
    """Create the run's story and task rows that are missing; returns every row by key.

    New rows start ``ready`` (stories) and ``pending`` (tasks), or ``escalated`` for a
    drifted task. Rows already there keep their status, so a rerun never moves a task
    back. ``runs.jira_file_hash`` is set; a different hash already there raises
    :class:`JiraPlanChangedError`. Flushes only.
    """
    if run.jira_file_hash not in (None, run_plan.jira_file_hash):
        raise JiraPlanChangedError(str(run.id), run.jira_file_hash, run_plan.jira_file_hash)
    run.jira_file_hash = run_plan.jira_file_hash
    drifted = run_plan.drifted_tasks()
    stories: dict[str, StoryRow] = {}
    rows: dict[str, TaskRow] = {}
    for story in run_plan.plan.stories:
        story_row = session.scalar(
            select(StoryRow).where(StoryRow.run_id == run.id, StoryRow.jira_key == story.key)
        )
        if story_row is None:
            story_row = StoryRow(
                run=run,
                jira_key=story.key,
                epic_jira_key=story.epic_key,
                title=story.summary,
                status=StoryStatus.READY,
            )
            session.add(story_row)
            session.flush()
        stories[story.key] = story_row
        for task in run_plan.story_tasks(story.key):
            row = session.scalar(
                select(TaskRow).where(
                    TaskRow.story_id == story_row.id, TaskRow.jira_key == task.key
                )
            )
            if row is None:
                if task.risk is None:  # the plan checks refuse this; keep mypy honest
                    raise PlanImportError([f"{task.key}: has no risk"])
                row = TaskRow(
                    story=story_row,
                    jira_key=task.key,
                    title=task.summary,
                    risk=Risk(task.risk),
                    status=TaskStatus.ESCALATED if task.key in drifted else TaskStatus.PENDING,
                    layer=task.layer,
                    files=list(task.files),
                    test_ids=[str(t) for t in task.test_ids],
                    linked_ids=[*task.ac_ids, *task.br_ids],
                    depends_on=list(task.depends_on),
                    subtasks=[c.text for c in task.checklist],
                )
                session.add(row)
            rows[task.key] = row
    session.flush()
    return PlanRows(stories, rows)


def add_rebuild_task(task: Task, config: FactoryConfig, run_id: str, session: Session) -> RunPlan:
    """Add a rebuild round's fix task to the run (decision 0137); returns the new plan.

    The task goes into ``plan.json``'s ``rebuild`` list and gets a ``pending`` row in its
    story. The Jira recording, its hash, and ``plan/plan.md`` are untouched. Repeat-safe:
    a task already in the list, or a row already there, is left as it is. Flushes only.
    """
    run_plan = read_run_plan(config, run_id)
    if run_plan is None:
        raise PlanImportError([f"run {run_id} has no plan.json; stage 3 writes it"])
    if task.story_key not in {s.key for s in run_plan.plan.stories}:
        raise PlanImportError([f"{task.key}: the plan has no story {task.story_key}"])
    if task.risk is None:
        raise PlanImportError([f"{task.key}: has no risk"])
    updated = run_plan.with_rebuild_task(task)
    if updated is not run_plan:
        write_run_plan(updated, config, run_id)
    story_row = session.scalar(
        select(StoryRow).where(
            StoryRow.run_id == uuid.UUID(run_id), StoryRow.jira_key == task.story_key
        )
    )
    if story_row is None:
        raise PlanImportError([f"{task.key}: story {task.story_key} has no row in run {run_id}"])
    found = session.scalar(
        select(TaskRow).where(TaskRow.story_id == story_row.id, TaskRow.jira_key == task.key)
    )
    if found is None:
        session.add(
            TaskRow(
                story=story_row,
                jira_key=task.key,
                title=task.summary,
                risk=Risk(task.risk),
                status=TaskStatus.PENDING,
                layer=task.layer,
                files=list(task.files),
                test_ids=[str(t) for t in task.test_ids],
                linked_ids=[*task.ac_ids, *task.br_ids],
                depends_on=list(task.depends_on),
                subtasks=[c.text for c in task.checklist],
            )
        )
        session.flush()
    return updated


def drift_escalation_id(run_id: str, subject: str) -> str:
    """The ID of the import's drift escalation for ``subject`` (a task key or an AC ID).

    It is not a task's numbered ID (:func:`~factory.escalation.stop_codes.escalation_id`),
    so a later escalation of the same task's chain never collides with it.
    """
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{IMPORT_STEP}/{subject}"))


def _unknown_ids(task: Task, index: SpecIndex) -> list[str]:
    unknown: list[str] = []
    for ident in (*task.ac_ids, *task.br_ids):
        try:
            index.get_by_id(ident)
        except SpecLookupError:
            unknown.append(ident)
    return unknown


def drift_escalations(
    run_plan: RunPlan, run_id: str, index: SpecIndex
) -> list[tuple[EscalationRequest, list[str]]]:
    """One request per drifted task, then one per uncovered AC, with the IDs it cites.

    A task request names the task and its story. An AC request names neither: no task
    covers the AC, so no code is written for it (brief §7.4).
    """
    tasks = {t.key: t for t in run_plan.plan.tasks}
    out: list[tuple[EscalationRequest, list[str]]] = []
    for key, findings in run_plan.drifted_tasks().items():
        task = tasks[key]
        out.append(
            (
                EscalationRequest(
                    escalation_id=drift_escalation_id(run_id, key),
                    run_id=run_id,
                    story_key=task.story_key,
                    task_key=key,
                    step=IMPORT_STEP,
                    code=StopCode.MISSING_INFO,
                    reason="; ".join(f"{f.subject}: {f.message}" for f in findings),
                    detector=DRIFT_DETECTOR,
                    details={"subjects": [f.subject for f in findings]},
                    question_id=None,
                ),
                _unknown_ids(task, index),
            )
        )
    for finding in run_plan.uncovered_acs():
        out.append(
            (
                EscalationRequest(
                    escalation_id=drift_escalation_id(run_id, finding.subject),
                    run_id=run_id,
                    story_key="",
                    task_key="",
                    step=IMPORT_STEP,
                    code=StopCode(finding.stop_code),
                    reason=f"{finding.subject}: {finding.message}",
                    detector=DRIFT_DETECTOR,
                    details={"subjects": [finding.subject]},
                    question_id=None,
                ),
                [finding.subject],
            )
        )
    return out


def record_drift_escalations(
    requests: Sequence[tuple[EscalationRequest, list[str]]],
    run: Run,
    tasks: Mapping[str, TaskRow],
    session: Session,
) -> list[str]:
    """Write one open ``escalations`` row per request, once (by its ID). Flushes only.

    Returns the IDs of the rows written now; a rerun returns none.
    """
    written: list[str] = []
    for request, ids in requests:
        row_id = uuid.UUID(request.escalation_id)
        if session.get(Escalation, row_id) is not None:
            continue
        written.append(request.escalation_id)
        task = tasks.get(request.task_key)
        session.add(
            Escalation(
                id=row_id,
                run_id=run.id,
                story_id=task.story_id if task is not None else None,
                task_id=task.id if task is not None else None,
                kind=EscalationKind.ESCALATION,
                stop_code=request.code,
                status=EscalationStatus.OPEN,
                ids=ids,
                question=request.reason,
                options=[],
            )
        )
    session.flush()
    return written


ImportEscalationSink = Callable[[EscalationRequest], None]
"""Hands one drift escalation on (issue and notification) once its row is committed."""

__all__ = [
    "APP_PLAN_PATH",
    "DRIFT_DETECTOR",
    "IMPORT_STEP",
    "PLAN_FILE",
    "RUN_PLAN_FORMAT",
    "STUCK_MISSING_INFO",
    "ImportEscalationSink",
    "JiraPlanChangedError",
    "PlanImportError",
    "PlanRows",
    "RunPlan",
    "add_rebuild_task",
    "commit_plan_to_app",
    "drift_escalation_id",
    "drift_escalations",
    "import_plan",
    "persist_plan",
    "plan_path",
    "read_run_plan",
    "record_drift_escalations",
    "recording_hash",
    "render_plan_markdown",
    "write_run_plan",
]
