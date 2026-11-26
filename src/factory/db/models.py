"""SQLAlchemy 2 models for the factory's own tables (brief §7.2).

The LangGraph checkpointer manages its own tables; they are not defined here.

Conventions:

- Every primary key is a UUID generated in Python (``uuid.uuid4``).
- Every timestamp is ``timestamptz`` (``DateTime(timezone=True)``), set by the database.
- Every enum is stored as a ``VARCHAR`` with a named ``CHECK`` constraint
  (``native_enum=False``), holding the enum's *value*. This keeps later
  migrations simple: adding a value changes a constraint, not a PostgreSQL type.
- JSON columns are ``JSONB`` on PostgreSQL and plain ``JSON`` elsewhere.
- Foreign keys are ``ON DELETE CASCADE``, except those from the audit tables
  (``events``, ``costs``, ``escalations``, ``session_records``) to ``runs``,
  ``stories``, and ``tasks``, which are ``ON DELETE RESTRICT`` (decision 0014).
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

#: Constraint and index names, so Alembic migrations are stable and readable.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

#: JSONB on PostgreSQL, JSON on any other backend (unit tests may use SQLite).
JsonType = JSON().with_variant(JSONB(), "postgresql")


# --------------------------------------------------------------------------- enums


class RunStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    STOPPED = "stopped"
    DONE = "done"
    FAILED = "failed"


class StoryStatus(enum.StrEnum):
    PENDING = "pending"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    ESCALATED = "escalated"
    DONE = "done"
    #: A hidden scenario linked to the story failed at staging (brief §7.9, decision 0088).
    NEEDS_REBUILD = "needs_rebuild"


class TaskStatus(enum.StrEnum):
    PENDING = "pending"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    AWAITING_APPROVAL = "awaiting_approval"
    ESCALATED = "escalated"
    DONE = "done"


class Risk(enum.StrEnum):
    """Jira task risk (brief §7.4)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Role(enum.StrEnum):
    """Session roles (brief §7.6). Values match the keys of ``models.roles``."""

    TEST_WRITER = "test_writer"
    TEST_REVIEWER = "test_reviewer"
    RESEARCHER = "researcher"
    PLANNER = "planner"
    CRITIC = "critic"
    IMPLEMENTER = "implementer"
    CODE_REVIEWER = "code_reviewer"
    FIX = "fix"
    DIAGNOSIS = "diagnosis"
    RETRO = "retro"
    HOLDOUT_TEST_WRITER = "holdout_test_writer"
    #: Stage 8's evidence summary (decision 0091).
    RELEASE_SUMMARIZER = "release_summarizer"


class SessionStatus(enum.StrEnum):
    """Handoff record status (brief §7.8)."""

    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


class StopCode(enum.StrEnum):
    """Stop codes (brief §7.10)."""

    MISSING_INFO = "STUCK-MISSING-INFO"
    CONFLICT = "STUCK-CONFLICT"
    RETRY_LIMIT = "STUCK-RETRY-LIMIT"
    LIMIT = "STUCK-LIMIT"
    PERMISSION = "STUCK-PERMISSION"
    POLICY = "STUCK-POLICY"
    SAFETY = "STUCK-SAFETY"


class EscalationKind(enum.StrEnum):
    """Which GitHub issue flow a row tracks (brief §7.10), by issue label."""

    ESCALATION = "escalation"  # factory-escalation
    PLAN_APPROVAL = "plan_approval"  # factory-plan-approval
    RELEASE = "release"  # factory-release


class EscalationStatus(enum.StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"


class Reviewer(enum.StrEnum):
    CRITIC = "critic"
    OWNER = "owner"


class Verdict(enum.StrEnum):
    PASS = "pass"
    REVISE = "revise"
    BLOCK = "block"


class CostMethod(enum.StrEnum):
    """How a session's cost was obtained (brief §7.11)."""

    SDK = "sdk"
    COMPUTED = "computed"


def _enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    """A VARCHAR enum column storing values, with a CHECK constraint called ``name``."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        length=max(len(m.value) for m in enum_cls),
        values_callable=lambda cls: [m.value for m in cls],
    )


# --------------------------------------------------------------------------- base


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    #: Columns shown by ``__repr__`` after ``id``.
    _repr_fields: ClassVar[tuple[str, ...]] = ()

    def __repr__(self) -> str:
        parts = [f"id={self.__dict__.get('id')!r}"]
        parts += [f"{name}={self.__dict__.get(name)!r}" for name in self._repr_fields]
        return f"{type(self).__name__}({', '.join(parts)})"


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _run_trace_id(context: Any) -> str:
    """The run's trace ID: its run UUID as 32 hex digits (decision 0042).

    The same value as ``factory.observability.tracing.trace_id_hex(run_id)``, which is
    the ID of the run's trace in Langfuse.
    """
    return uuid.UUID(str(context.get_current_parameters()["run_id"])).hex


def _trace_id() -> Mapped[str]:
    return mapped_column(String(32), nullable=False, default=_run_trace_id)


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


def _fk(target: str, *, nullable: bool = False) -> Mapped[Any]:
    return mapped_column(
        Uuid, ForeignKey(target, ondelete="CASCADE"), nullable=nullable, index=True
    )


def _audit_fk(target: str, *, nullable: bool = False) -> Mapped[Any]:
    """A foreign key from an audit table to ``runs``/``stories``/``tasks`` (decision 0014).

    ``ON DELETE RESTRICT``: a run, story, or task cannot be deleted while audit rows
    (``events``, ``costs``, ``escalations``, ``session_records``) still point at it.
    """
    return mapped_column(
        Uuid, ForeignKey(target, ondelete="RESTRICT"), nullable=nullable, index=True
    )


# --------------------------------------------------------------------------- tables


class Run(Base):
    __tablename__ = "runs"
    _repr_fields = ("status", "pack_sha")

    id: Mapped[uuid.UUID] = _uuid_pk()
    status: Mapped[RunStatus] = mapped_column(
        _enum(RunStatus, "run_status"), default=RunStatus.PENDING, nullable=False
    )
    pack_sha: Mapped[str | None] = mapped_column(String(64))
    jira_file_hash: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    stories: Mapped[list[Story]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )


class Story(Base):
    __tablename__ = "stories"
    __table_args__ = (UniqueConstraint("run_id", "jira_key"),)
    _repr_fields = ("jira_key", "status")

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = _fk("runs.id")
    jira_key: Mapped[str] = mapped_column(String(32), nullable=False)
    epic_jira_key: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[StoryStatus] = mapped_column(
        _enum(StoryStatus, "story_status"), default=StoryStatus.PENDING, nullable=False
    )
    branch: Mapped[str | None] = mapped_column(String(255))
    pr_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    run: Mapped[Run] = relationship(back_populates="stories")
    tasks: Mapped[list[Task]] = relationship(
        back_populates="story", cascade="all, delete-orphan", passive_deletes=True
    )


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (UniqueConstraint("story_id", "jira_key"),)
    _repr_fields = ("jira_key", "status", "risk")

    id: Mapped[uuid.UUID] = _uuid_pk()
    story_id: Mapped[uuid.UUID] = _fk("stories.id")
    jira_key: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    risk: Mapped[Risk] = mapped_column(_enum(Risk, "task_risk"), nullable=False)
    status: Mapped[TaskStatus] = mapped_column(
        _enum(TaskStatus, "task_status"), default=TaskStatus.PENDING, nullable=False
    )
    layer: Mapped[str | None] = mapped_column(String(64))
    #: Files the task may change (at most 8, checked by the plan checks).
    files: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    #: ``@AC-xxx`` / ``@AC-xxx:<slice>`` tags proving the task is done.
    test_ids: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    #: Linked AC and BR IDs.
    linked_ids: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    #: Jira keys of the tasks this task depends on.
    depends_on: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    #: Checklist items from the Jira sub-task description.
    subtasks: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    story: Mapped[Story] = relationship(back_populates="tasks")
    attempts: Mapped[list[Attempt]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    plan_reviews: Mapped[list[PlanReview]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )


class Attempt(Base):
    """One failed check, by error fingerprint (brief §7.10).

    ``source`` names the attempt that failed, such as the test run ``attempt-2``, so
    recording the same failure of the same attempt twice adds no row (decision 0044).
    ``reset_by`` is the escalation whose answer reset the task's count (brief §7.10 step
    5, decision 0057): the row stays as history, and only rows with no reset are counted.
    """

    __tablename__ = "attempts"
    __table_args__ = (
        Index(None, "task_id", "check_name", "fingerprint"),
        UniqueConstraint("task_id", "check_name", "fingerprint", "source"),
    )
    _repr_fields = ("check_name", "fingerprint")

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = _fk("tasks.id")
    check_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SHA-256 hex digest of the normalized error.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    reset_by: Mapped[uuid.UUID | None] = _fk("escalations.id", nullable=True)
    created_at: Mapped[datetime] = _created_at()

    task: Mapped[Task] = relationship(back_populates="attempts")


class Event(Base):
    """One row per state change; feeds the run timeline (brief §7.2, §7.11)."""

    __tablename__ = "events"
    __table_args__ = (Index(None, "run_id", "created_at"),)
    _repr_fields = ("kind", "message")

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = _audit_fk("runs.id")
    story_id: Mapped[uuid.UUID | None] = _audit_fk("stories.id", nullable=True)
    task_id: Mapped[uuid.UUID | None] = _audit_fk("tasks.id", nullable=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    #: The run's trace in Langfuse; set from ``run_id`` on insert.
    trace_id: Mapped[str] = _trace_id()
    created_at: Mapped[datetime] = _created_at()


class SessionRecord(Base):
    """A session handoff record (brief §7.8)."""

    __tablename__ = "session_records"
    __table_args__ = (
        Index(None, "story_id", "task_id"),
        UniqueConstraint("story_id", "seq"),
    )
    _repr_fields = ("session", "status")

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = _audit_fk("runs.id")
    story_id: Mapped[uuid.UUID] = _audit_fk("stories.id")
    #: Save order within the story: 1, 2, 3, ... (decision 0037). Records are read and
    #: trimmed in this order, never by ``created_at``, which ties within a second or a
    #: transaction.
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Null for story-level sessions (test writer, test reviewer).
    task_id: Mapped[uuid.UUID | None] = _audit_fk("tasks.id", nullable=True)
    role: Mapped[Role] = mapped_column(_enum(Role, "session_role"), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    #: ``<run>/<story>/<task>/<role>/<attempt>``.
    session: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    status: Mapped[SessionStatus] = mapped_column(
        _enum(SessionStatus, "session_status"), nullable=False
    )
    #: Filled by the orchestrator from tool output only.
    verified: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    #: Filled by the agent, validated with Pydantic.
    agent_notes: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict, nullable=False)
    #: True once trimmed to ``verified`` + ``followUps`` (brief §7.8).
    trimmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    #: The run's trace in Langfuse; set from ``run_id`` on insert.
    trace_id: Mapped[str] = _trace_id()
    created_at: Mapped[datetime] = _created_at()


class Escalation(Base):
    """A GitHub-issue flow: escalation, plan approval, or release go/no-go (brief §7.10)."""

    __tablename__ = "escalations"
    __table_args__ = (
        CheckConstraint(
            "kind != 'escalation' OR stop_code IS NOT NULL", name="escalation_has_stop_code"
        ),
    )
    _repr_fields = ("kind", "stop_code", "status")

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = _audit_fk("runs.id")
    story_id: Mapped[uuid.UUID | None] = _audit_fk("stories.id", nullable=True)
    task_id: Mapped[uuid.UUID | None] = _audit_fk("tasks.id", nullable=True)
    kind: Mapped[EscalationKind] = mapped_column(
        _enum(EscalationKind, "escalation_kind"), default=EscalationKind.ESCALATION, nullable=False
    )
    stop_code: Mapped[StopCode | None] = mapped_column(_enum(StopCode, "escalation_stop_code"))
    status: Mapped[EscalationStatus] = mapped_column(
        _enum(EscalationStatus, "escalation_status"),
        default=EscalationStatus.OPEN,
        nullable=False,
    )
    #: Requirement IDs the question cites.
    ids: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")
    options: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    #: Issue URL, or the dry-run file path under ``runs/<run-id>/github/``.
    issue_ref: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Decision(Base):
    """An owner answer, also written to ``docs/decisions/`` (brief §7.10 step 5).

    One per escalation (decision 0057). ``doc_path`` is relative to the app repository.
    """

    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("escalation_id"),)
    _repr_fields = ("title",)

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID | None] = _fk("runs.id", nullable=True)
    escalation_id: Mapped[uuid.UUID | None] = _fk("escalations.id", nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    doc_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Cost(Base):
    """Cost and tokens of one agent session (brief §7.11, §7.16, §7.17).

    ``session`` is the session's name, ``<run>/<story>/<task or ->/<role>/<attempt>``, so
    writing the same session's cost again adds no row (decision 0045).
    """

    __tablename__ = "costs"
    _repr_fields = ("session", "role", "model", "cost_usd")

    id: Mapped[uuid.UUID] = _uuid_pk()
    session: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    run_id: Mapped[uuid.UUID] = _audit_fk("runs.id")
    story_id: Mapped[uuid.UUID | None] = _audit_fk("stories.id", nullable=True)
    task_id: Mapped[uuid.UUID | None] = _audit_fk("tasks.id", nullable=True)
    session_record_id: Mapped[uuid.UUID | None] = _fk("session_records.id", nullable=True)
    role: Mapped[Role] = mapped_column(_enum(Role, "cost_role"), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    cost_method: Mapped[CostMethod] = mapped_column(
        _enum(CostMethod, "cost_method"), nullable=False
    )
    #: Spend the LLM proxy reports for the session key, for reconciliation.
    proxy_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    created_at: Mapped[datetime] = _created_at()


class PlanReview(Base):
    """One critique verdict or owner plan approval (brief §7.2, §7.15)."""

    __tablename__ = "plan_reviews"
    __table_args__ = (
        UniqueConstraint("task_id", "round", "reviewer"),
        CheckConstraint("verdict = 'block' OR stop_code IS NULL", name="stop_code_only_on_block"),
        CheckConstraint(
            "reviewer != 'critic' OR verdict != 'block' OR stop_code IN "
            "('STUCK-MISSING-INFO', 'STUCK-CONFLICT', 'STUCK-POLICY', 'STUCK-SAFETY')",
            name="critic_block_names_stop_code",
        ),
        CheckConstraint("round >= 1", name="round_positive"),
    )
    _repr_fields = ("round", "reviewer", "verdict")

    id: Mapped[uuid.UUID] = _uuid_pk()
    task_id: Mapped[uuid.UUID] = _fk("tasks.id")
    round: Mapped[int] = mapped_column(Integer, nullable=False)
    reviewer: Mapped[Reviewer] = mapped_column(_enum(Reviewer, "plan_reviewer"), nullable=False)
    verdict: Mapped[Verdict] = mapped_column(_enum(Verdict, "plan_verdict"), nullable=False)
    findings: Mapped[list[Any]] = mapped_column(JsonType, default=list, nullable=False)
    #: Block reason (critic's reason, or the owner's ``block: <reason>``).
    reason: Mapped[str | None] = mapped_column(Text)
    stop_code: Mapped[StopCode | None] = mapped_column(_enum(StopCode, "plan_review_stop_code"))
    created_at: Mapped[datetime] = _created_at()

    task: Mapped[Task] = relationship(back_populates="plan_reviews")


__all__ = [
    "NAMING_CONVENTION",
    "Attempt",
    "Base",
    "Cost",
    "CostMethod",
    "Decision",
    "Escalation",
    "EscalationKind",
    "EscalationStatus",
    "Event",
    "PlanReview",
    "Reviewer",
    "Risk",
    "Role",
    "Run",
    "RunStatus",
    "SessionRecord",
    "SessionStatus",
    "StopCode",
    "Story",
    "StoryStatus",
    "Task",
    "TaskStatus",
    "Verdict",
]
