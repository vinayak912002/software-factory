"""From failed hidden scenarios to a rebuild round (decision 0137, E4-S2-T4).

The story's locked tests passed while a hidden scenario failed, so a fix task that only
reruns them passes with no change. A failed scenario therefore rebuilds its story tests
first: the factory reopens the locked tests with one finding per failed AC, stage 4
writes a test the current code fails, a fresh reviewer approves it, and it is locked
again. Then one fix task ``<story>-R<n>`` runs the normal RPI chain (E4-S2-T5).

What builders may know (owner, decision 0137): only the failed AC IDs and a fixed
category the factory derives (:func:`failure_category`). Never the scenario's text, its
HS ID, or the expected and actual values. The round file keeps the HS IDs for the owner
(``scenarios``); nothing passes them to a bundle.

The guard: :data:`REBUILD_ROUNDS` automatic round(s) per story. A story whose ACs fail
again after its rounds gets no new round but one story-level ``STUCK-RETRY-LIMIT``
escalation (``limit: rebuild_rounds``, ID :func:`rebuild_escalation_id`). Its answer
(:func:`answer_rebuild_escalation`) lets the run go on to the go or no-go gate, where the
owner sees the remaining failures.

Files: ``runs/<run>/rebuild/<story>/round-<n>.json`` (``factory-rebuild/1``). The same
report gives the same round, so :func:`plan_rebuild` is repeat-safe.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.config import FactoryConfig
from factory.db.models import Escalation, EscalationKind, EscalationStatus, StopCode, StoryStatus
from factory.db.models import Story as StoryRow
from factory.escalation.stop_codes import ESCALATION_NAMESPACE, EscalationRequest
from factory.observability.events import EventSink

if TYPE_CHECKING:
    from factory.escalation.resume import RecordedDecision
    from factory.graph.nodes import StageUpdate
    from factory.graph.state import EscalationRef, RiskValue, RunState, StoryState, TaskState
    from factory.jira.plan_loader import JiraPlan, Task
    from factory.release.verifier import HsMapEntry, ScenarioResult

REBUILD_FORMAT: Final = "factory-rebuild/1"
#: Automatic rebuild rounds per story (owner, decision 0137).
REBUILD_ROUNDS: Final = 1
#: The escalation's ``details.limit`` once a story's rounds are used up.
REBUILD_LIMIT: Final = "rebuild_rounds"
#: The step a rebuild escalation names.
STEP: Final = "rebuild"
#: The event written once per new round.
PLANNED_EVENT: Final = "rebuild_planned"
#: The event written once when a story's rounds are used up.
ESCALATED_EVENT: Final = "rebuild_escalated"

Category = Literal["not run", "crashed", "wrong exit status", "wrong output"]
CATEGORIES: Final[tuple[Category, ...]] = (
    "not run",
    "crashed",
    "wrong exit status",
    "wrong output",
)

_EXCEPTION = re.compile(r"^[a-z_]+: (?P<cls>[A-Za-z_][A-Za-z0-9_.]*)$")
_WHOLE = re.compile(r"^[+-]?\d+$")


class RebuildError(Exception):
    """A rebuild round cannot be planned or answered (see the message)."""


def failure_category(expected: str, actual: str) -> Category:
    """The fixed category of a failed scenario, from its expected and actual values.

    - ``not run``: ``actual`` is ``not run``;
    - ``crashed``: ``actual`` is ``<outcome>: <ExceptionClass>`` and the class is not
      ``AssertionError``;
    - ``wrong exit status``: both values are whole numbers;
    - ``wrong output``: anything else, including a withheld value.
    """
    if actual.strip() == "not run":
        return "not run"
    raised = _EXCEPTION.match(actual.strip())
    if raised is not None and raised["cls"].rsplit(".", 1)[-1] != "AssertionError":
        return "crashed"
    if _WHOLE.match(expected.strip()) and _WHOLE.match(actual.strip()):
        return "wrong exit status"
    return "wrong output"


def rebuild_dir(config: FactoryConfig, run_id: str, story_key: str) -> Path:
    return config.runs_dir(run_id) / "rebuild" / story_key


def round_path(config: FactoryConfig, run_id: str, story_key: str, number: int) -> Path:
    return rebuild_dir(config, run_id, story_key) / f"round-{number}.json"


def rebuild_task_key(story_key: str, number: int) -> str:
    """The round's fix task: ``<story>-R<n>``, for example ``TLDR-25-R1``."""
    return f"{story_key}-R{number}"


def rebuild_escalation_id(run_id: str, story_key: str) -> str:
    """The ID of the story's escalation once its rebuild rounds are used up."""
    return str(uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/{story_key}/{STEP}"))


def ac_finding(ac_id: str, category: str) -> dict[str, str]:
    """The stage-4 writer's finding for one failed AC: its ID and category only."""
    return {
        "cites": ac_id,
        "text": (
            f"An independent check of {ac_id} failed ({category}). Add or change a test "
            f"for {ac_id} that the current code fails, from the AC's text and its BRs."
        ),
    }


@dataclass(frozen=True)
class RebuildAc:
    id: str
    category: Category

    def to_json(self) -> dict[str, str]:
        return {"id": self.id, "category": self.category}


@dataclass(frozen=True)
class RebuildRound:
    """One story's rebuild round, as saved in ``round-<n>.json``.

    ``scenarios`` (HS IDs) is for the owner only; :meth:`for_builders` leaves it out.
    """

    story_key: str
    number: int
    acs: tuple[RebuildAc, ...]
    report: str
    scenarios: tuple[str, ...]

    @property
    def task_key(self) -> str:
        return rebuild_task_key(self.story_key, self.number)

    def findings(self) -> list[dict[str, str]]:
        return [ac_finding(ac.id, ac.category) for ac in self.acs]

    def for_builders(self) -> dict[str, Any]:
        """What a builder may see: the round and its ``{id, category}`` pairs."""
        return {"round": self.number, "acs": [ac.to_json() for ac in self.acs]}

    def to_json(self) -> dict[str, Any]:
        return {
            "format": REBUILD_FORMAT,
            "story": self.story_key,
            "round": self.number,
            "task": self.task_key,
            "acs": [ac.to_json() for ac in self.acs],
            "report": self.report,
            "scenarios": list(self.scenarios),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> RebuildRound:
        if data.get("format") != REBUILD_FORMAT:
            raise RebuildError(f"not a {REBUILD_FORMAT} round: {data.get('format')!r}")
        return cls(
            story_key=str(data["story"]),
            number=int(data["round"]),
            acs=tuple(RebuildAc(str(a["id"]), a["category"]) for a in data["acs"]),
            report=str(data["report"]),
            scenarios=tuple(str(s) for s in data["scenarios"]),
        )


def read_rounds(config: FactoryConfig, run_id: str, story_key: str) -> list[RebuildRound]:
    """The story's rebuild rounds, oldest first."""
    folder = rebuild_dir(config, run_id, story_key)
    if not folder.is_dir():
        return []
    found: list[tuple[int, Path]] = []
    for path in folder.glob("round-*.json"):
        suffix = path.stem.removeprefix("round-")
        if suffix.isdigit():
            found.append((int(suffix), path))
    return [
        RebuildRound.from_json(json.loads(path.read_text(encoding="utf-8")))
        for _n, path in sorted(found)
    ]


def latest_round(config: FactoryConfig, run_id: str, story_key: str) -> RebuildRound | None:
    rounds = read_rounds(config, run_id, story_key)
    return rounds[-1] if rounds else None


def rebuild_pr_id(story_key: str, number: int) -> str:
    """The round's pull request: ``<story>-r<n>`` (``github/prs/<story>-r<n>.json``)."""
    return f"{story_key}-r{number}"


def current_round(config: FactoryConfig, run_id: str, story_key: str) -> RebuildRound | None:
    """The story's rebuild round still being built: its latest round whose pull request
    is not merged, else ``None``.

    While it is set, stages 4 to 6 work on the round's ``-r<n>`` branch and pull request.
    Once that pull request is merged, the story is back on its first branch's names, so a
    later no-go reopen (decision 0091), which plans no round, never picks a merged
    ``-r<n>`` branch again.
    """
    from factory.release.pr import read_pr

    found = latest_round(config, run_id, story_key)
    if found is None:
        return None
    pr = read_pr(config, run_id, rebuild_pr_id(story_key, found.number))
    if pr is not None and pr.get("merged") is True:
        return None
    return found


def round_of_task(config: FactoryConfig, run_id: str, task_key: str) -> RebuildRound | None:
    """The rebuild round whose fix task is ``task_key``, or ``None`` for any other task."""
    from factory.jira.plan_loader import parse_rebuild_task_key

    parsed = parse_rebuild_task_key(task_key)
    if parsed is None:
        return None
    path = round_path(config, run_id, *parsed)
    if not path.is_file():
        raise RebuildError(f"{task_key} is a rebuild task, but {path} does not exist")
    return RebuildRound.from_json(json.loads(path.read_text(encoding="utf-8")))


def story_worktree(config: FactoryConfig, run_id: str, story_key: str, *, summary: str) -> Path:
    """The story's worktree, on the current rebuild round's ``-r<n>`` branch when there is
    one (:func:`current_round`), else on its first branch."""
    from factory.graph.worktree import create_worktree

    found = current_round(config, run_id, story_key)
    return create_worktree(
        run_id,
        story_key,
        config,
        summary=summary,
        rebuild_round=found.number if found is not None else None,
    )


_RISK_ORDER: Final = {"low": 0, "medium": 1, "high": 2}


def rebuild_task(plan: JiraPlan, found: RebuildRound) -> Task:
    """The round's fix task ``<story>-R<n>`` (decision 0137). It has no Jira issue.

    - ``ac_ids``: the round's ACs; ``br_ids``: the BRs of the story's tasks that carry
      them; ``test_ids``: the ACs' plain tags (each selects every slice of its AC);
    - ``files``: every file of the story's tasks; no dependencies, no checklist;
    - ``risk``: the highest among the story's tasks that carry those ACs, so a high-risk
      fix still gets the owner's plan approval.
    """
    from factory.jira import plan_loader as loader

    acs = [ac.id for ac in found.acs]
    own = plan.tasks_of(found.story_key)
    carrying = [t for t in own if set(t.ac_ids) & set(acs)] or list(own)
    files = list(dict.fromkeys(f for t in own for f in t.files))
    brs = list(dict.fromkeys(b for t in carrying for b in t.br_ids))
    risks = [t.risk for t in carrying if t.risk in _RISK_ORDER]
    layers = list(dict.fromkeys(t.layer for t in carrying if t.layer))
    return loader.Task(
        key=found.task_key,
        id=f"rebuild-{found.number}",
        summary="Fix after an independent check: " + ", ".join(acs),
        story_key=found.story_key,
        layer=layers[0] if len(layers) == 1 else None,
        risk=max(risks, key=lambda r: _RISK_ORDER[r]) if risks else "high",
        files=tuple(files),
        ac_ids=tuple(acs),
        br_ids=tuple(brs),
        test_ids=tuple(loader.TestId(ac) for ac in acs),
        depends_on=(),
        checklist=(),
    )


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    temp.replace(path)


@dataclass(frozen=True)
class StoryFailure:
    """A story's failed ACs (with categories, in map order) and the scenarios behind them."""

    story_key: str
    acs: tuple[RebuildAc, ...]
    scenarios: tuple[str, ...]


def story_failures(
    results: Sequence[ScenarioResult],
    hs_map: Mapping[str, HsMapEntry],
    plan: JiraPlan,
) -> tuple[list[StoryFailure], list[str]]:
    """The failed scenarios grouped by story (plan order), and the ACs no task cites.

    HS → ACs through the map, ACs → stories through the plan's tasks. An AC linked to
    several failed scenarios takes the category of the first one.
    """
    from factory.release.verifier import HoldoutError

    category: dict[str, Category] = {}
    scenarios_of: dict[str, list[str]] = {}
    for result in results:
        if result.passed:
            continue
        if result.hs_id not in hs_map:
            raise HoldoutError(f"{result.hs_id} is not in the HS-to-AC map")
        for ac in hs_map[result.hs_id].ac_ids:
            category.setdefault(ac, failure_category(result.expected, result.actual))
            scenarios_of.setdefault(ac, []).append(result.hs_id)
    failures: list[StoryFailure] = []
    cited: set[str] = set()
    for story in plan.stories:
        own = {a for t in plan.tasks_of(story.key) for a in t.ac_ids}
        acs = [a for a in category if a in own]
        if not acs:
            continue
        cited |= set(acs)
        hs: list[str] = []
        for ac in acs:
            hs += [h for h in scenarios_of[ac] if h not in hs]
        failures.append(
            StoryFailure(story.key, tuple(RebuildAc(a, category[a]) for a in acs), tuple(hs))
        )
    return failures, [a for a in category if a not in cited]


@dataclass(frozen=True)
class RebuildPlan:
    """What one hidden-scenario report did to its stories.

    - ``rounds``: the stories rebuilt now (new rounds, or this report's own rounds again);
    - ``escalations``: open rebuild escalations (rounds used up, no answer yet);
    - ``answered``: stories whose rebuild escalation the owner answered;
    - ``skipped``: stories escalated for another reason, left as they are;
    - ``unmapped_acs``: failed ACs no task cites.
    """

    report: str
    rounds: tuple[RebuildRound, ...] = ()
    escalations: tuple[EscalationRequest, ...] = ()
    answered: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    unmapped_acs: tuple[str, ...] = ()
    tasks: tuple[Task, ...] = ()
    """Each round's fix task (:func:`rebuild_task`), in the order of ``rounds``."""

    @property
    def stories(self) -> tuple[str, ...]:
        return tuple(r.story_key for r in self.rounds)

    @property
    def waiting(self) -> bool:
        """Whether a rebuild escalation waits for the owner."""
        return bool(self.escalations)


def _question(story_key: str, rounds: Sequence[RebuildRound], failure: StoryFailure) -> str:
    done = "; ".join(
        f"round {r.number}: " + ", ".join(f"{a.id} ({a.category})" for a in r.acs) for r in rounds
    )
    still = ", ".join(f"{a.id} ({a.category})" for a in failure.acs)
    return (
        f"{story_key} was rebuilt {len(rounds)} time(s) after independent checks failed "
        f"({done}), and these checks still fail: {still}. At most {REBUILD_ROUNDS} automatic "
        f"rebuild round(s) are allowed per story. Answer to let the run go on to the go or "
        f"no-go gate, which lists the failures; say there what should happen to the story."
    )


def _escalation_request(
    run_id: str, story_key: str, rounds: Sequence[RebuildRound], failure: StoryFailure
) -> EscalationRequest:
    return EscalationRequest(
        escalation_id=rebuild_escalation_id(run_id, story_key),
        run_id=run_id,
        story_key=story_key,
        task_key="",
        step=STEP,
        code=StopCode.RETRY_LIMIT,
        reason=_question(story_key, rounds, failure),
        detector="retry_limit",
        details={
            "limit": REBUILD_LIMIT,
            "rebuild_rounds": REBUILD_ROUNDS,
            "rounds": [r.for_builders() for r in rounds],
            "acs": [a.to_json() for a in failure.acs],
        },
        question_id=None,
    )


def plan_rebuild(
    report_label: str,
    results: Sequence[ScenarioResult],
    hs_map: Mapping[str, HsMapEntry],
    plan: JiraPlan,
    config: FactoryConfig,
    run_id: str,
    session_factory: sessionmaker[Session],
    *,
    on_event: EventSink | None = None,
) -> RebuildPlan:
    """Plan rebuild rounds for the stories of a report's failed scenarios (decision 0137).

    For each story with a failed AC (an ``escalated`` story is ``skipped``):

    - this report already made one of its rounds: the round again, nothing changed;
    - a rebuild escalation exists: open → waiting in ``escalations``, resolved →
      ``answered``; no new round either way;
    - fewer than :data:`REBUILD_ROUNDS` rounds: a new round. The story row goes to
      ``needs_rebuild``, the locked tests are reopened by the factory
      (:func:`~factory.escalation.reopen.factory_reopen`, one finding per failed AC), then
      ``round-<n>.json`` is written and one ``story_reopened`` event (HS and AC IDs);
    - else: one story-level ``STUCK-RETRY-LIMIT`` escalation row (``limit:
      rebuild_rounds``), the story row ``escalated``, one ``rebuild_escalated`` event.

    The round file is written last, so a crash before it is finished by a rerun.
    """
    from factory.escalation.reopen import factory_reopen
    from factory.release.verifier import REOPENED_EVENT

    emit = on_event or (lambda _kind, _message, _data: None)
    failures, unmapped = story_failures(results, hs_map, plan)
    run_uuid = uuid.UUID(run_id)
    rounds: list[RebuildRound] = []
    escalations: list[EscalationRequest] = []
    answered: list[str] = []
    skipped: list[str] = []
    for failure in failures:
        key = failure.story_key
        earlier = read_rounds(config, run_id, key)
        same = next((r for r in earlier if r.report == report_label), None)
        if same is not None:
            rounds.append(same)
            continue
        ident = uuid.UUID(rebuild_escalation_id(run_id, key))
        with session_factory() as session, session.begin():
            row = session.scalar(
                select(StoryRow).where(StoryRow.run_id == run_uuid, StoryRow.jira_key == key)
            )
            if row is None:
                raise RebuildError(f"story {key} has no row in run {run_id}")
            asked = session.get(Escalation, ident)
            if asked is not None:
                if asked.status == EscalationStatus.RESOLVED:
                    answered.append(key)
                else:
                    escalations.append(_escalation_request(run_id, key, earlier, failure))
                continue
            if row.status == StoryStatus.ESCALATED:
                skipped.append(key)
                continue
            if len(earlier) >= REBUILD_ROUNDS:
                request = _escalation_request(run_id, key, earlier, failure)
                row.status = StoryStatus.ESCALATED
                session.add(
                    Escalation(
                        id=ident,
                        run_id=run_uuid,
                        story_id=row.id,
                        task_id=None,
                        kind=EscalationKind.ESCALATION,
                        stop_code=StopCode.RETRY_LIMIT,
                        status=EscalationStatus.OPEN,
                        ids=[a.id for a in failure.acs],
                        question=request.reason,
                        options=[],
                    )
                )
                escalations.append(request)
                new_escalation = True
            else:
                from factory.jira.importer import add_rebuild_task

                row.status = StoryStatus.NEEDS_REBUILD
                draft = RebuildRound(
                    key, len(earlier) + 1, failure.acs, report_label, failure.scenarios
                )
                add_rebuild_task(rebuild_task(plan, draft), config, run_id, session)
                new_escalation = False
        if new_escalation:
            emit(
                ESCALATED_EVENT,
                f"{key}: rebuild rounds used up; escalated {StopCode.RETRY_LIMIT.value}",
                {"story": key, "escalation_id": str(ident), "ac_ids": [a.id for a in failure.acs]},
            )
            continue
        new = RebuildRound(key, len(earlier) + 1, failure.acs, report_label, failure.scenarios)
        factory_reopen(
            config,
            run_id,
            key,
            task_key=new.task_key,
            rebuild_round=new.number,
            findings=new.findings(),
            on_event=on_event,
        )
        _write_json(round_path(config, run_id, key, new.number), new.to_json())
        rounds.append(new)
        emit(
            REOPENED_EVENT,
            f"story {key} rebuild round {new.number} from hidden scenario(s) "
            f"{', '.join(new.scenarios)}",
            {
                "story": key,
                "round": new.number,
                "hs_ids": list(new.scenarios),
                "ac_ids": [a.id for a in new.acs],
            },
        )
        emit(
            PLANNED_EVENT,
            f"{key}: rebuild round {new.number} planned for "
            + ", ".join(f"{a.id} ({a.category})" for a in new.acs),
            {"story": key, "round": new.number, "task": new.task_key, **new.for_builders()},
        )
    return RebuildPlan(
        report_label,
        tuple(rounds),
        tuple(escalations),
        tuple(answered),
        tuple(skipped),
        tuple(unmapped),
        tuple(rebuild_task(plan, r) for r in rounds),
    )


def rebuild_update(state: RunState, rebuild: RebuildPlan) -> StageUpdate:
    """The staging stage's update for a rebuild plan (the router reads ``reopened``).

    Rebuilt stories go to ``needs_rebuild`` and ``reopened``, so the router sends the run
    to ``tests``. A waiting escalation marks its story ``escalated`` and stops the run
    (resume with ``Command(goto="staging")`` once answered); an answered one marks its
    story ``done`` again, and the run goes on.
    """
    stories: dict[str, StoryState] = {}
    refs: dict[str, EscalationRef] = {}

    def with_status(key: str, status: Any) -> None:
        if key in state["stories"]:
            story: StoryState = {**state["stories"][key]}
            story["status"] = status
            stories[key] = story

    tasks: dict[str, TaskState] = {}
    for found in rebuild.rounds:
        with_status(found.story_key, "needs_rebuild")
        story = stories.get(found.story_key)
        if story is None:
            continue
        # The round's fix task joins the story; stage 6 reviews, opens, and merges the
        # round's own pull request, so the first one's review and link are dropped.
        if found.task_key not in story["task_keys"]:
            story["task_keys"] = [*story["task_keys"], found.task_key]
        story.pop("review_status", None)
        story.pop("pr_url", None)
        story.pop("fix_status", None)
        task = next((t for t in rebuild.tasks if t.key == found.task_key), None)
        if task is not None and found.task_key not in state["tasks"]:
            tasks[found.task_key] = {
                "jira_key": found.task_key,
                "story_key": found.story_key,
                "status": "pending",
                "risk": cast("RiskValue", task.risk),
                "depends_on": [],
                "attempts": 0,
            }
    for request in rebuild.escalations:
        with_status(request.story_key, "escalated")
        refs[request.escalation_id] = {
            "id": request.escalation_id,
            "kind": "escalation",
            "status": "open",
            "stop_code": request.code.value,
        }
    for key in rebuild.answered:
        ident = rebuild_escalation_id(state["run_id"], key)
        with_status(key, "done")
        refs[ident] = {
            "id": ident,
            "kind": "escalation",
            "status": "resolved",
            "stop_code": StopCode.RETRY_LIMIT.value,
        }
    # A waiting escalation pauses the run first; the rounds go on once it is answered.
    update: StageUpdate = {
        "stage": "staging",
        "reopened": [] if rebuild.waiting else list(rebuild.stories),
    }
    if stories:
        update["stories"] = stories
    if tasks:
        update["tasks"] = tasks
    if refs:
        update["escalations"] = refs
    if rebuild.waiting:
        update["status"] = "stopped"
    return update


def answer_rebuild_escalation(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    story_key: str,
    answer_text: str,
    *,
    author: str | None = None,
    now: Callable[[], datetime] | None = None,
) -> RecordedDecision:
    """Record the owner's answer to the story's rebuild escalation.

    The answer is recorded like any other (:func:`~factory.escalation.resume.record_answer`),
    with the decision file committed alone in the app clone on ``app_default_branch``,
    since the story's code is merged and its worktree removed. The story row goes back to
    ``done``: the run goes on to the gate. Repeat-safe with the same answer.
    """
    from factory.escalation.resume import ResumeError, record_answer

    app = config.app_dir()
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=app,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if branch != config.app_default_branch:
        raise RebuildError(f"app clone: on {branch or '?'}, not {config.app_default_branch}")
    ident = rebuild_escalation_id(run_id, story_key)
    with session_factory() as session, session.begin():
        if session.get(Escalation, uuid.UUID(ident)) is None:
            raise RebuildError(f"{story_key} has no rebuild escalation in run {run_id}")
        try:
            recorded = record_answer(
                ident,
                answer_text,
                session,
                config=config,
                worktree=app,
                author=author,
                now=now or (lambda: datetime.now(UTC)),
            )
        except ResumeError as error:
            raise RebuildError(str(error)) from error
        story = session.scalar(
            select(StoryRow).where(
                StoryRow.run_id == uuid.UUID(run_id), StoryRow.jira_key == story_key
            )
        )
        if story is not None and story.status in (StoryStatus.IN_PROGRESS, StoryStatus.ESCALATED):
            story.status = StoryStatus.DONE
    return recorded


__all__ = [
    "CATEGORIES",
    "ESCALATED_EVENT",
    "PLANNED_EVENT",
    "REBUILD_FORMAT",
    "REBUILD_LIMIT",
    "REBUILD_ROUNDS",
    "STEP",
    "Category",
    "RebuildAc",
    "RebuildError",
    "RebuildPlan",
    "RebuildRound",
    "StoryFailure",
    "ac_finding",
    "answer_rebuild_escalation",
    "current_round",
    "failure_category",
    "latest_round",
    "plan_rebuild",
    "read_rounds",
    "rebuild_dir",
    "rebuild_escalation_id",
    "rebuild_pr_id",
    "rebuild_task",
    "rebuild_task_key",
    "rebuild_update",
    "round_of_task",
    "round_path",
    "story_failures",
    "story_worktree",
]
