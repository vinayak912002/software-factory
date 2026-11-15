"""``costs.session``: the session a cost row belongs to (decision 0045).

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-15

With ``session`` (``<run>/<story>/<task or ->/<role>/<attempt>``) unique, writing the
same session's cost twice adds nothing, so a graph node that reruns after a crash never
counts a session's spend twice against the task or run budget. Rows saved before this
revision are backfilled with their own ID, which keeps each one counted once.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNIQUE = "uq_costs_session"


def upgrade() -> None:
    op.add_column("costs", sa.Column("session", sa.String(length=512), nullable=True))
    op.execute("UPDATE costs SET session = CAST(id AS TEXT)")
    op.alter_column("costs", "session", existing_type=sa.String(length=512), nullable=False)
    op.create_unique_constraint(op.f(UNIQUE), "costs", ["session"])


def downgrade() -> None:
    op.drop_constraint(op.f(UNIQUE), "costs", type_="unique")
    op.drop_column("costs", "session")
