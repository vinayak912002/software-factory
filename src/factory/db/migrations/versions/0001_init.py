"""Initial schema: the factory's ten tables (brief 7.2).

Revision ID: 0001
Revises:
Create Date: 2026-11-13

Generated with ``alembic revision --autogenerate`` from ``factory.db.metadata``.
Audit-table foreign keys (``events``, ``costs``, ``escalations``, ``session_records``
to ``runs``/``stories``/``tasks``) are ``ON DELETE RESTRICT`` (decision 0014).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "running",
                "stopped",
                "done",
                "failed",
                name="run_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("pack_sha", sa.String(length=64), nullable=True),
        sa.Column("jira_file_hash", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_runs")),
    )
    op.create_table(
        "stories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("jira_key", sa.String(length=32), nullable=False),
        sa.Column("epic_jira_key", sa.String(length=32), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "ready",
                "in_progress",
                "escalated",
                "done",
                name="story_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("branch", sa.String(length=255), nullable=True),
        sa.Column("pr_url", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_stories_run_id_runs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stories")),
        sa.UniqueConstraint("run_id", "jira_key", name=op.f("uq_stories_run_id_jira_key")),
    )
    op.create_index(op.f("ix_stories_run_id"), "stories", ["run_id"], unique=False)
    op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("jira_key", sa.String(length=32), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "risk",
            sa.Enum(
                "low", "medium", "high", name="task_risk", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "ready",
                "in_progress",
                "awaiting_approval",
                "escalated",
                "done",
                name="task_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("layer", sa.String(length=64), nullable=True),
        sa.Column(
            "files",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "test_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "linked_ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "depends_on",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "subtasks",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("commit_sha", sa.String(length=40), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["story_id"], ["stories.id"], name=op.f("fk_tasks_story_id_stories"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
        sa.UniqueConstraint("story_id", "jira_key", name=op.f("uq_tasks_story_id_jira_key")),
    )
    op.create_index(op.f("ix_tasks_story_id"), "tasks", ["story_id"], unique=False)
    op.create_table(
        "attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("check_name", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_attempts_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attempts")),
    )
    op.create_index(op.f("ix_attempts_task_id"), "attempts", ["task_id"], unique=False)
    op.create_index(
        op.f("ix_attempts_task_id_check_name_fingerprint"),
        "attempts",
        ["task_id", "check_name", "fingerprint"],
        unique=False,
    )
    op.create_table(
        "escalations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "escalation",
                "plan_approval",
                "release",
                name="escalation_kind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "stop_code",
            sa.Enum(
                "STUCK-MISSING-INFO",
                "STUCK-CONFLICT",
                "STUCK-RETRY-LIMIT",
                "STUCK-LIMIT",
                "STUCK-PERMISSION",
                "STUCK-POLICY",
                "STUCK-SAFETY",
                name="escalation_stop_code",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "resolved",
                name="escalation_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "ids",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column(
            "options",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("issue_ref", sa.Text(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind != 'escalation' OR stop_code IS NOT NULL",
            name=op.f("ck_escalations_escalation_has_stop_code"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_escalations_run_id_runs"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_escalations_story_id_stories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_escalations_task_id_tasks"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_escalations")),
    )
    op.create_index(op.f("ix_escalations_run_id"), "escalations", ["run_id"], unique=False)
    op.create_index(op.f("ix_escalations_story_id"), "escalations", ["story_id"], unique=False)
    op.create_index(op.f("ix_escalations_task_id"), "escalations", ["task_id"], unique=False)
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "data",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_events_run_id_runs"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_events_story_id_stories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_events_task_id_tasks"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
    )
    op.create_index(op.f("ix_events_run_id"), "events", ["run_id"], unique=False)
    op.create_index(
        op.f("ix_events_run_id_created_at"), "events", ["run_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_events_story_id"), "events", ["story_id"], unique=False)
    op.create_index(op.f("ix_events_task_id"), "events", ["task_id"], unique=False)
    op.create_table(
        "plan_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False),
        sa.Column(
            "reviewer",
            sa.Enum(
                "critic", "owner", name="plan_reviewer", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column(
            "verdict",
            sa.Enum(
                "pass",
                "revise",
                "block",
                name="plan_verdict",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "findings",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "stop_code",
            sa.Enum(
                "STUCK-MISSING-INFO",
                "STUCK-CONFLICT",
                "STUCK-RETRY-LIMIT",
                "STUCK-LIMIT",
                "STUCK-PERMISSION",
                "STUCK-POLICY",
                "STUCK-SAFETY",
                name="plan_review_stop_code",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reviewer != 'critic' OR verdict != 'block' OR stop_code IN "
            "('STUCK-MISSING-INFO', 'STUCK-CONFLICT', 'STUCK-POLICY', 'STUCK-SAFETY')",
            name=op.f("ck_plan_reviews_critic_block_names_stop_code"),
        ),
        sa.CheckConstraint(
            "verdict = 'block' OR stop_code IS NULL",
            name=op.f("ck_plan_reviews_stop_code_only_on_block"),
        ),
        sa.CheckConstraint("round >= 1", name=op.f("ck_plan_reviews_round_positive")),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_plan_reviews_task_id_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plan_reviews")),
        sa.UniqueConstraint(
            "task_id", "round", "reviewer", name=op.f("uq_plan_reviews_task_id_round_reviewer")
        ),
    )
    op.create_index(op.f("ix_plan_reviews_task_id"), "plan_reviews", ["task_id"], unique=False)
    op.create_table(
        "session_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column(
            "role",
            sa.Enum(
                "test_writer",
                "test_reviewer",
                "researcher",
                "planner",
                "critic",
                "implementer",
                "code_reviewer",
                "fix",
                "diagnosis",
                "retro",
                "holdout_test_writer",
                name="session_role",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("session", sa.String(length=512), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "done",
                "failed",
                "stopped",
                name="session_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "verified",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "agent_notes",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("trimmed", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runs.id"],
            name=op.f("fk_session_records_run_id_runs"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_session_records_story_id_stories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_session_records_task_id_tasks"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_session_records")),
        sa.UniqueConstraint("session", name=op.f("uq_session_records_session")),
    )
    op.create_index(op.f("ix_session_records_run_id"), "session_records", ["run_id"], unique=False)
    op.create_index(
        op.f("ix_session_records_story_id"), "session_records", ["story_id"], unique=False
    )
    op.create_index(
        op.f("ix_session_records_story_id_task_id"),
        "session_records",
        ["story_id", "task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_session_records_task_id"), "session_records", ["task_id"], unique=False
    )
    op.create_table(
        "costs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("story_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("session_record_id", sa.Uuid(), nullable=True),
        sa.Column(
            "role",
            sa.Enum(
                "test_writer",
                "test_reviewer",
                "researcher",
                "planner",
                "critic",
                "implementer",
                "code_reviewer",
                "fix",
                "diagnosis",
                "retro",
                "holdout_test_writer",
                name="cost_role",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("tier", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column(
            "cost_method",
            sa.Enum(
                "sdk", "computed", name="cost_method", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("proxy_cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_costs_run_id_runs"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["session_record_id"],
            ["session_records.id"],
            name=op.f("fk_costs_session_record_id_session_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["story_id"],
            ["stories.id"],
            name=op.f("fk_costs_story_id_stories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_costs_task_id_tasks"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_costs")),
    )
    op.create_index(op.f("ix_costs_run_id"), "costs", ["run_id"], unique=False)
    op.create_index(
        op.f("ix_costs_session_record_id"), "costs", ["session_record_id"], unique=False
    )
    op.create_index(op.f("ix_costs_story_id"), "costs", ["story_id"], unique=False)
    op.create_index(op.f("ix_costs_task_id"), "costs", ["task_id"], unique=False)
    op.create_table(
        "decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("escalation_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("doc_path", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["escalation_id"],
            ["escalations.id"],
            name=op.f("fk_decisions_escalation_id_escalations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runs.id"], name=op.f("fk_decisions_run_id_runs"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_decisions")),
    )
    op.create_index(
        op.f("ix_decisions_escalation_id"), "decisions", ["escalation_id"], unique=False
    )
    op.create_index(op.f("ix_decisions_run_id"), "decisions", ["run_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_decisions_run_id"), table_name="decisions")
    op.drop_index(op.f("ix_decisions_escalation_id"), table_name="decisions")
    op.drop_table("decisions")
    op.drop_index(op.f("ix_costs_task_id"), table_name="costs")
    op.drop_index(op.f("ix_costs_story_id"), table_name="costs")
    op.drop_index(op.f("ix_costs_session_record_id"), table_name="costs")
    op.drop_index(op.f("ix_costs_run_id"), table_name="costs")
    op.drop_table("costs")
    op.drop_index(op.f("ix_session_records_task_id"), table_name="session_records")
    op.drop_index(op.f("ix_session_records_story_id_task_id"), table_name="session_records")
    op.drop_index(op.f("ix_session_records_story_id"), table_name="session_records")
    op.drop_index(op.f("ix_session_records_run_id"), table_name="session_records")
    op.drop_table("session_records")
    op.drop_index(op.f("ix_plan_reviews_task_id"), table_name="plan_reviews")
    op.drop_table("plan_reviews")
    op.drop_index(op.f("ix_events_task_id"), table_name="events")
    op.drop_index(op.f("ix_events_story_id"), table_name="events")
    op.drop_index(op.f("ix_events_run_id_created_at"), table_name="events")
    op.drop_index(op.f("ix_events_run_id"), table_name="events")
    op.drop_table("events")
    op.drop_index(op.f("ix_escalations_task_id"), table_name="escalations")
    op.drop_index(op.f("ix_escalations_story_id"), table_name="escalations")
    op.drop_index(op.f("ix_escalations_run_id"), table_name="escalations")
    op.drop_table("escalations")
    op.drop_index(op.f("ix_attempts_task_id_check_name_fingerprint"), table_name="attempts")
    op.drop_index(op.f("ix_attempts_task_id"), table_name="attempts")
    op.drop_table("attempts")
    op.drop_index(op.f("ix_tasks_story_id"), table_name="tasks")
    op.drop_table("tasks")
    op.drop_index(op.f("ix_stories_run_id"), table_name="stories")
    op.drop_table("stories")
    op.drop_table("runs")
