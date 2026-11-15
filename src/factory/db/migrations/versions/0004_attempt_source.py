"""``attempts.source``: the attempt a failure belongs to (decision 0044).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-15

With ``source`` (such as the test run ``attempt-2``) unique per task, check, and
fingerprint, recording the same failure of the same attempt twice adds nothing, so a
graph node that reruns after a crash never counts a failure twice. Rows saved before
this revision are backfilled with their own ID, which keeps each one counted once.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNIQUE = "uq_attempts_task_id_check_name_fingerprint_source"


def upgrade() -> None:
    op.add_column("attempts", sa.Column("source", sa.String(length=128), nullable=True))
    op.execute("UPDATE attempts SET source = CAST(id AS TEXT)")
    op.alter_column("attempts", "source", existing_type=sa.String(length=128), nullable=False)
    op.create_unique_constraint(
        op.f(UNIQUE), "attempts", ["task_id", "check_name", "fingerprint", "source"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f(UNIQUE), "attempts", type_="unique")
    op.drop_column("attempts", "source")
