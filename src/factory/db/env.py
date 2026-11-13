"""Alembic environment for the factory's own tables (brief §7.2).

Reads ``DATABASE_URL`` via :func:`factory.db.session.database_url`, not via
``load_config`` (which also needs the LLM proxy settings). The LangGraph checkpointer
manages its own tables, so autogenerate ignores any table not in ``factory.db.metadata``.

Run only by Alembic (``uv run alembic -c src/factory/db/alembic.ini ...``); importing this
module outside Alembic raises, because ``alembic.context`` is not configured.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.schema import SchemaItem

from factory.db import metadata
from factory.db.session import database_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def include_object(
    obj: SchemaItem,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Ignore reflected tables the factory does not own (e.g. LangGraph checkpoints)."""
    return not (type_ == "table" and reflected and name not in metadata.tables)


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of running it (``alembic upgrade head --sql``)."""
    context.configure(
        url=database_url(),
        target_metadata=metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=metadata,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
