"""Tests for factory.db.session."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from factory.db.session import (
    DatabaseUrlMissingError,
    database_url,
    get_engine,
    get_session_factory,
)

URL = "postgresql+psycopg://factory:factory@localhost:5432/factory"


def test_database_url_prefers_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite://from-file\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", URL)
    assert database_url(tmp_path / ".env") == URL


@pytest.mark.parametrize(
    "line",
    [f"DATABASE_URL={URL}", f'DATABASE_URL="{URL}"', f"export DATABASE_URL='{URL}'"],
)
def test_database_url_falls_back_to_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, line: str
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"# comment\nOTHER=1\n{line}\n", encoding="utf-8")
    assert database_url(env) == URL


def test_database_url_missing_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    (tmp_path / ".env").write_text("DATABASE_URL=\n", encoding="utf-8")
    with pytest.raises(DatabaseUrlMissingError):
        database_url(tmp_path / ".env")
    with pytest.raises(DatabaseUrlMissingError):
        database_url(tmp_path / "absent.env")


def test_engine_cached_and_session_factory_works() -> None:
    engine = get_engine("sqlite://")
    assert get_engine("sqlite://") is engine
    factory = get_session_factory(engine)
    with factory() as session:
        assert session.execute(text("SELECT 1")).scalar() == 1
