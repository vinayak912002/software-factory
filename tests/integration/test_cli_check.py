"""``factory check`` end to end (E0-S5-T2).

Runs against the committed fixture packs in ``tests/fixtures/``. ``ready-pack`` is a small
synthetic pack whose limits match ``factory.yaml.example``; ``broken-pack`` is a copy with
``03-test-plan.md`` removed. Neither is a real pack, and both holdout files are made up.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from factory.cli import EXIT_CONFIG_ERROR, EXIT_NOT_READY, app
from factory.config import get_config

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
READY_PACK = FIXTURES / "ready-pack"
BROKEN_PACK = FIXTURES / "broken-pack"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clear_config_cache() -> None:
    get_config.cache_clear()


def _check(*args: str, env: dict[str, str | None] | None = None) -> tuple[int, str, str]:
    result = runner.invoke(app, ["check", *args], env=ENV if env is None else env)
    return result.exit_code, result.stdout, result.stderr


def test_ready_pack_prints_ready() -> None:
    code, out, _ = _check("--config", str(TEMPLATE), str(READY_PACK))
    assert code == 0
    assert out.strip() == "READY"


def test_broken_pack_prints_not_ready_and_the_problem() -> None:
    code, out, _ = _check("--config", str(TEMPLATE), str(BROKEN_PACK))
    assert code == EXIT_NOT_READY
    lines = out.strip().splitlines()
    assert lines[0] == "NOT READY"
    assert "- Missing required document: build-input/03-test-plan.md" in lines[1:]


def test_pack_path_defaults_to_config(tmp_path: Path) -> None:
    config = tmp_path / "factory.yaml"
    text = TEMPLATE.read_text(encoding="utf-8")
    config.write_text(
        text.replace(
            "pack_path: examples/<pack-name>/<pack-name>", f"pack_path: {READY_PACK.as_posix()}"
        ),
        encoding="utf-8",
    )
    code, out, _ = _check("--config", str(config))
    assert code == 0
    assert out.strip() == "READY"


def test_config_from_factory_config_env_var() -> None:
    code, out, _ = _check(str(READY_PACK), env={**ENV, "FACTORY_CONFIG": str(TEMPLATE)})
    assert code == 0
    assert out.strip() == "READY"


def test_config_error_is_reported_with_exit_2() -> None:
    env: dict[str, str | None] = {**ENV, "LLM_PROXY_URL": None}
    code, out, err = _check("--config", str(TEMPLATE), str(READY_PACK), env=env)
    assert code == EXIT_CONFIG_ERROR
    assert "READY" not in out
    assert "environment variable LLM_PROXY_URL is not set" in err


def test_missing_pack_folder_is_not_ready(tmp_path: Path) -> None:
    code, out, _ = _check("--config", str(TEMPLATE), str(tmp_path / "nope"))
    assert code == EXIT_NOT_READY
    assert out.startswith("NOT READY")


def test_factory_entry_point_is_installed() -> None:
    scripts = Path(sys.executable).parent
    exe = shutil.which("factory", path=str(scripts))
    assert exe is not None, "the `factory` console script is not installed"
    env = {**os.environ, **ENV}
    env.pop("FACTORY_CONFIG", None)
    ready = subprocess.run(
        [exe, "check", "--config", str(TEMPLATE), str(READY_PACK)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert (ready.returncode, ready.stdout.strip()) == (0, "READY")
    broken = subprocess.run(
        [exe, "check", "--config", str(TEMPLATE), str(BROKEN_PACK)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert broken.returncode == EXIT_NOT_READY
    assert broken.stdout.startswith("NOT READY")
