"""Session role ``release_summarizer`` (decision 0091).

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-27

Stage 8's evidence summary is written by a session of its own role (the owner's choice).
``session_records.role`` and ``costs.role`` are ``VARCHAR`` columns with named ``CHECK``
constraints (decision 0014), so adding the value replaces both constraints. The new value
is shorter than ``holdout_test_writer``, so the columns keep their width.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = (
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
)
_NEW = (*_OLD, "release_summarizer")
_CHECKS = (("session_records", "session_role"), ("costs", "cost_role"))


def _condition(values: Sequence[str]) -> str:
    return "role IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _replace(values: Sequence[str]) -> None:
    for table, name in _CHECKS:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(op.f(f"ck_{table}_{name}"), type_="check")
            batch.create_check_constraint(op.f(f"ck_{table}_{name}"), _condition(values))


def upgrade() -> None:
    _replace(_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM costs WHERE role = 'release_summarizer'")
    op.execute("DELETE FROM session_records WHERE role = 'release_summarizer'")
    _replace(_OLD)
