"""LangGraph run state (brief §7.1).

State is kept small: IDs, statuses, and paths only. Code, logs, and evidence live in git
and files. Every value is a plain JSON type (``str``, ``int``, ``float``, ``list``,
``dict``), so checkpoints serialize without custom types and without the checkpoint
serializer's type allow-list (decision 0023).

Status values are the ``factory.db.models`` enum values as plain strings, so state and
database rows use the same words. A unit test keeps the two in step.
"""

from __future__ import annotations

from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import TypeAdapter

Stage = Literal[
    "trigger",
    "readiness",
    "spec_index",
    "jira_import",
    "tests",
    "build",
    "verify_merge",
    "staging",
    "evidence_gate",
    "production",
    "close",
]
"""The eleven stages of one cycle (brief §3), stage 0 to stage 10, in order."""

STAGES: tuple[Stage, ...] = (
    "trigger",
    "readiness",
    "spec_index",
    "jira_import",
    "tests",
    "build",
    "verify_merge",
    "staging",
    "evidence_gate",
    "production",
    "close",
)

RunStatusValue = Literal["pending", "running", "stopped", "done", "failed"]
StoryStatusValue = Literal["pending", "ready", "in_progress", "escalated", "done", "needs_rebuild"]
TestsStatusValue = Literal["approved", "locked", "escalated"]
ReviewStatusValue = Literal["clean", "changes_requested", "escalated"]
FixStatusValue = Literal["committed", "escalated"]
TaskStatusValue = Literal[
    "pending", "ready", "in_progress", "awaiting_approval", "escalated", "done"
]
RiskValue = Literal["low", "medium", "high"]
StopCodeValue = Literal[
    "STUCK-MISSING-INFO",
    "STUCK-CONFLICT",
    "STUCK-RETRY-LIMIT",
    "STUCK-LIMIT",
    "STUCK-PERMISSION",
    "STUCK-POLICY",
    "STUCK-SAFETY",
]
EscalationKindValue = Literal["escalation", "plan_approval", "release"]
EscalationStatusValue = Literal["open", "resolved"]


class StoryState(TypedDict):
    """One Jira story in the run plan, keyed by its Jira key in ``RunState.stories``."""

    jira_key: str
    status: StoryStatusValue
    task_keys: list[str]
    """Jira keys of the story's tasks, in plan order."""
    branch: NotRequired[str]
    pr_url: NotRequired[str]
    test_files: NotRequired[list[str]]
    """The story's test files from its latest test-writer round, app-relative (stage 4)."""
    tests_result: NotRequired[str]
    """That round's result file, relative to ``workspace_root`` (decision 0061)."""
    tests_status: NotRequired[TestsStatusValue]
    """Where the story's stage-4 chain ended: ``approved``, then ``locked`` once its tests
    are locked (decision 0063), or ``escalated`` (decision 0062)."""
    tests_review: NotRequired[str]
    """The last test-reviewer verdict file, relative to ``workspace_root`` (decision 0062)."""
    tests_lock: NotRequired[str]
    """The story's test lock file, relative to ``workspace_root`` (decision 0063)."""
    review_round: NotRequired[int]
    """The story's latest code-review round (decision 0068)."""
    review_status: NotRequired[ReviewStatusValue]
    """How that round ended: ``clean`` (to merge), ``changes_requested`` (to a fix round),
    or ``escalated``."""
    code_review: NotRequired[str]
    """That round's file, relative to ``workspace_root`` (decision 0068)."""
    fix_round: NotRequired[int]
    """The story's latest fix round (decision 0069)."""
    fix_status: NotRequired[FixStatusValue]
    """How that round ended: ``committed`` (back to review) or ``escalated``."""
    code_fix: NotRequired[str]
    """That fix round's file, relative to ``workspace_root`` (decision 0069)."""


class TaskState(TypedDict):
    """One Jira task in the run plan, keyed by its Jira key in ``RunState.tasks``."""

    jira_key: str
    story_key: str
    status: TaskStatusValue
    risk: RiskValue
    depends_on: list[str]
    """Jira keys of tasks that block this one."""
    attempts: int
    commit_sha: NotRequired[str]


class EscalationRef(TypedDict):
    """A pointer to one escalation row; the question and answer live in the database."""

    id: str
    kind: EscalationKindValue
    status: EscalationStatusValue
    stop_code: NotRequired[StopCodeValue]
    """Set only when ``kind`` is ``escalation`` (brief §7.10)."""
    task_key: NotRequired[str]


class CostState(TypedDict):
    """Running cost totals in USD; per-session rows live in the ``costs`` table."""

    total_usd: float
    by_role: dict[str, float]


def merge_by_key[V](left: dict[str, V], right: dict[str, V]) -> dict[str, V]:
    """Reducer: a node's update replaces entries by key and keeps the others.

    Nodes return only the stories, tasks, or escalations they changed. Writing the same
    entry twice gives the same result, so a rerun node stays safe to repeat (brief §7.1).
    """
    return {**left, **right}


class RunState(TypedDict):
    """The orchestrator's state for one run. Only the orchestrator writes it (brief §7.1)."""

    run_id: str
    """The ``runs.id`` UUID, as a string."""
    stage: Stage
    """The stage the run last entered."""
    status: RunStatusValue
    stories: Annotated[dict[str, StoryState], merge_by_key]
    tasks: Annotated[dict[str, TaskState], merge_by_key]
    escalations: Annotated[dict[str, EscalationRef], merge_by_key]
    costs: CostState
    reopened: list[str]
    """Story keys sent back to stage 5 by a failed hidden scenario or a no-go (brief §3)."""


_RUN_STATE_ADAPTER: TypeAdapter[RunState] = TypeAdapter(RunState)


def validate_run_state(data: object) -> RunState:
    """Check ``data`` against ``RunState`` in strict mode; raise ``pydantic.ValidationError``.

    Strict mode refuses coercion, so ``"3"`` is not accepted for ``attempts``.
    """
    return _RUN_STATE_ADAPTER.validate_python(data, strict=True)


def new_run_state(run_id: str) -> RunState:
    """The state a new run starts with: stage 0, ``pending``, no plan loaded yet."""
    return {
        "run_id": run_id,
        "stage": "trigger",
        "status": "pending",
        "stories": {},
        "tasks": {},
        "escalations": {},
        "costs": {"total_usd": 0.0, "by_role": {}},
        "reopened": [],
    }
