"""``attempts.reset_by`` and one ``decisions`` row per escalation (decision 0057).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-16

When the owner answers an escalation, the task's attempt count is reset (brief §7.10
step 5). The rows stay as history: ``reset_by`` names the escalation whose answer reset
them, and only rows with no reset are counted. ``decisions.escalation_id`` is unique, so
recording the same answer twice adds no second decision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("attempts", sa.Column("reset_by", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_attempts_reset_by"), "attempts", ["reset_by"], unique=False)
    op.create_foreign_key(
        op.f("fk_attempts_reset_by_escalations"),
        "attempts",
        "escalations",
        ["reset_by"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(op.f("uq_decisions_escalation_id"), "decisions", ["escalation_id"])


def downgrade() -> None:
    op.drop_constraint(op.f("uq_decisions_escalation_id"), "decisions", type_="unique")
    op.drop_constraint(op.f("fk_attempts_reset_by_escalations"), "attempts", type_="foreignkey")
    op.drop_index(op.f("ix_attempts_reset_by"), table_name="attempts")
    op.drop_column("attempts", "reset_by")
