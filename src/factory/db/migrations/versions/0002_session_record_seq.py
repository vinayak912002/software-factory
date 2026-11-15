"""Save order for session records: ``session_records.seq`` (decision 0037).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-15

Generated with ``alembic revision --autogenerate``, then given a backfill. Rows saved
before this revision get ``seq`` 1, 2, 3, ... per story in the order ``get_records``
read them until now (``created_at``, ``attempt``, ``session``), so their order does not
change. The column is added as nullable, backfilled, then made not null.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL = """
UPDATE session_records SET seq = numbered.n
FROM (
    SELECT id, ROW_NUMBER() OVER (
        PARTITION BY story_id ORDER BY created_at, attempt, session
    ) AS n
    FROM session_records
) AS numbered
WHERE session_records.id = numbered.id
"""


def upgrade() -> None:
    op.add_column("session_records", sa.Column("seq", sa.Integer(), nullable=True))
    op.execute(BACKFILL)
    op.alter_column("session_records", "seq", existing_type=sa.Integer(), nullable=False)
    op.create_unique_constraint(
        op.f("uq_session_records_story_id_seq"), "session_records", ["story_id", "seq"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("uq_session_records_story_id_seq"), "session_records", type_="unique")
    op.drop_column("session_records", "seq")
