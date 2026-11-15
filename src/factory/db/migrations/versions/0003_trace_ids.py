"""Trace IDs on ``events`` and ``session_records`` (decision 0042).

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-15

A run's trace ID is its run UUID as 32 hex digits, so rows saved before this revision
are backfilled from their ``run_id`` exactly. Each column is added as nullable,
backfilled, then made not null.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("events", "session_records")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("trace_id", sa.String(length=32), nullable=True))
        op.execute(f"UPDATE {table} SET trace_id = replace(CAST(run_id AS TEXT), '-', '')")
        op.alter_column(table, "trace_id", existing_type=sa.String(length=32), nullable=False)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_column(table, "trace_id")
