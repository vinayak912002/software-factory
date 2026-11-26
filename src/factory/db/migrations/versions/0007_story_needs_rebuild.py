"""``stories.status`` may be ``needs_rebuild`` (decision 0088).

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-26

A hidden scenario that fails at staging reopens the stories linked to it through the
HS-to-AC map (brief §7.9). The status is a ``VARCHAR`` with a named ``CHECK`` constraint
(decision 0014), so adding the value widens the column and replaces the constraint.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = ("pending", "ready", "in_progress", "escalated", "done")
_NEW = (*_OLD, "needs_rebuild")
_CHECK = "story_status"


def _condition(values: Sequence[str]) -> str:
    return "status IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def upgrade() -> None:
    with op.batch_alter_table("stories") as batch:
        batch.drop_constraint(op.f(f"ck_stories_{_CHECK}"), type_="check")
        batch.alter_column(
            "status",
            existing_type=sa.String(length=max(len(v) for v in _OLD)),
            type_=sa.String(length=max(len(v) for v in _NEW)),
            existing_nullable=False,
        )
        batch.create_check_constraint(op.f(f"ck_stories_{_CHECK}"), _condition(_NEW))


def downgrade() -> None:
    op.execute("UPDATE stories SET status = 'ready' WHERE status = 'needs_rebuild'")
    with op.batch_alter_table("stories") as batch:
        batch.drop_constraint(op.f(f"ck_stories_{_CHECK}"), type_="check")
        batch.alter_column(
            "status",
            existing_type=sa.String(length=max(len(v) for v in _NEW)),
            type_=sa.String(length=max(len(v) for v in _OLD)),
            existing_nullable=False,
        )
        batch.create_check_constraint(op.f(f"ck_stories_{_CHECK}"), _condition(_OLD))
