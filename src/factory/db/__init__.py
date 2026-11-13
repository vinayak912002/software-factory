"""SQLAlchemy models and Alembic migrations."""

from factory.db.models import Base

#: The factory's table metadata, for Alembic's ``target_metadata``.
metadata = Base.metadata

__all__ = ["Base", "metadata"]
