"""Database engine and session helpers.

The database URL comes from the ``DATABASE_URL`` environment variable (brief §6). When it
is not set, ``DATABASE_URL`` is read from a ``.env`` file in the current directory, so
``uv run alembic ...`` works from the repository root without exporting it first. Only
that one variable is read from ``.env``; nothing else is loaded into the environment.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

DATABASE_URL_ENV_VAR = "DATABASE_URL"
DOTENV_PATH = Path(".env")


class DatabaseUrlMissingError(RuntimeError):
    """``DATABASE_URL`` is not set in the environment or in ``.env``."""


def _from_dotenv(path: Path) -> str | None:
    if not path.is_file():
        return None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        if sep and key.strip() == DATABASE_URL_ENV_VAR:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            return value or None
    return None


def database_url(dotenv_path: Path = DOTENV_PATH) -> str:
    """Return ``DATABASE_URL`` from the environment, else from ``dotenv_path``."""
    url = os.environ.get(DATABASE_URL_ENV_VAR) or _from_dotenv(dotenv_path)
    if not url:
        raise DatabaseUrlMissingError(
            f"{DATABASE_URL_ENV_VAR} is not set; set it in the environment or in .env "
            "(see .env.example)"
        )
    return url


@lru_cache(maxsize=8)
def _engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def get_engine(url: str | None = None) -> Engine:
    """Return the (cached) engine for ``url``, or for ``database_url()`` when omitted."""
    return _engine_for(url or database_url())


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Return a session factory bound to ``engine`` (default: ``get_engine()``)."""
    return sessionmaker(bind=engine or get_engine(), expire_on_commit=False)


__all__ = [
    "DATABASE_URL_ENV_VAR",
    "DatabaseUrlMissingError",
    "database_url",
    "get_engine",
    "get_session_factory",
]
