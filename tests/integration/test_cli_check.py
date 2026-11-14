"""``factory check`` end to end (E0-S5-T2).

Runs against the committed fixture packs in ``tests/fixtures/``. ``ready-pack`` is a small
synthetic pack whose limits match ``factory.yaml.example``; ``broken-pack`` is a copy with
``03-test-plan.md`` removed. Neither is a real pack, and both holdout files are made up.

The Jira plan (E0-S7-T2) is ``jira/ready-recording``, which matches ``ready-pack``, or
``jira/broken-recording``, which breaks five §7.4 rules. The config is the template with
``project_key: PROJ`` and ``recording_dir`` set to the ready recording.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from factory.cli import EXIT_CONFIG_ERROR, EXIT_NOT_READY, FINDINGS_HEADER, app
from factory.config import get_config

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
READY_PACK = FIXTURES / "ready-pack"
BROKEN_PACK = FIXTURES / "broken-pack"
READY_RECORDING = FIXTURES / "jira" / "ready-recording"
BROKEN_RECORDING = FIXTURES / "jira" / "broken-recording"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}

runner = CliRunner()


@pytest.fixture(autouse=True)
def _clear_config_cache() -> None:
    get_config.cache_clear()


def _write_config(path: Path, pack_path: Path | None = None) -> Path:
    text = TEMPLATE.read_text(encoding="utf-8")
    text = text.replace("project_key: <KEY>", "project_key: PROJ")
    text = text.replace(
        "recording_dir: examples/<pack-name>-jira", f"recording_dir: {READY_RECORDING.as_posix()}"
    )
    if pack_path is not None:
        text = text.replace(
            "pack_path: examples/<pack-name>/<pack-name>", f"pack_path: {pack_path.as_posix()}"
        )
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def config(tmp_path: Path) -> str:
    return str(_write_config(tmp_path / "factory.yaml"))


def _check(*args: str, env: dict[str, str | None] | None = None) -> tuple[int, str, str]:
    result = runner.invoke(app, ["check", *args], env=ENV if env is None else env)
    return result.exit_code, result.stdout, result.stderr


def test_ready_pack_prints_ready(config: str) -> None:
    code, out, _ = _check("--config", config, str(READY_PACK))
    assert code == 0
    assert out.strip() == "READY"


def test_broken_pack_prints_not_ready_and_the_problem(config: str) -> None:
    code, out, _ = _check("--config", config, str(BROKEN_PACK))
    assert code == EXIT_NOT_READY
    lines = out.strip().splitlines()
    assert lines[0] == "NOT READY"
    assert "- Missing required document: build-input/03-test-plan.md" in lines[1:]


def test_pack_path_defaults_to_config(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "factory.yaml", READY_PACK)
    code, out, _ = _check("--config", str(config))
    assert code == 0
    assert out.strip() == "READY"


def test_config_from_factory_config_env_var(config: str) -> None:
    code, out, _ = _check(str(READY_PACK), env={**ENV, "FACTORY_CONFIG": config})
    assert code == 0
    assert out.strip() == "READY"


def test_config_error_is_reported_with_exit_2(config: str) -> None:
    env: dict[str, str | None] = {**ENV, "LLM_PROXY_URL": None}
    code, out, err = _check("--config", config, str(READY_PACK), env=env)
    assert code == EXIT_CONFIG_ERROR
    assert "READY" not in out
    assert "environment variable LLM_PROXY_URL is not set" in err


def test_missing_pack_folder_is_not_ready(tmp_path: Path, config: str) -> None:
    code, out, _ = _check("--config", config, str(tmp_path / "nope"))
    assert code == EXIT_NOT_READY
    assert out.startswith("NOT READY")


def test_factory_entry_point_is_installed(config: str) -> None:
    scripts = Path(sys.executable).parent
    exe = shutil.which("factory", path=str(scripts))
    assert exe is not None, "the `factory` console script is not installed"
    env = {**os.environ, **ENV}
    env.pop("FACTORY_CONFIG", None)
    ready = subprocess.run(
        [exe, "check", "--config", config, str(READY_PACK)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert (ready.returncode, ready.stdout.strip()) == (0, "READY")
    broken = subprocess.run(
        [exe, "check", "--config", config, str(BROKEN_PACK)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert broken.returncode == EXIT_NOT_READY
    assert broken.stdout.startswith("NOT READY")


# --- Jira plan (E0-S7-T2) ----------------------------------------------------------------


def test_broken_recording_prints_not_ready_and_each_fault(config: str) -> None:
    code, out, _ = _check("--config", config, str(READY_PACK), "--jira", str(BROKEN_RECORDING))
    assert code == EXIT_NOT_READY
    lines = out.strip().splitlines()
    assert lines[0] == "NOT READY"
    for expected in [
        "- PROJ-3: lists 9 files (at most 8)",
        "- PROJ-6: has no risk (must be low, medium, or high)",
        "- AC-001 belongs to 2 stories (PROJ-2, PROJ-5)",
        "- Dependency cycle: PROJ-3 -> PROJ-4 -> PROJ-3",
    ]:
        assert expected in lines
    assert any(line.startswith("- PROJ-3: file lib/extra.py is outside") for line in lines)


def test_jira_option_overrides_recording_dir(config: str, tmp_path: Path) -> None:
    code, out, _ = _check("--config", config, str(READY_PACK), "--jira", str(tmp_path / "none"))
    assert code == EXIT_NOT_READY
    assert "- Jira plan: No recording.json in" in out


def test_pack_and_plan_problems_are_reported_together(config: str) -> None:
    code, out, _ = _check("--config", config, str(BROKEN_PACK), "--jira", str(BROKEN_RECORDING))
    assert code == EXIT_NOT_READY
    assert "- Missing required document: build-input/03-test-plan.md" in out
    assert "- PROJ-6: has no risk (must be low, medium, or high)" in out


def test_drift_findings_are_listed_but_still_ready(config: str, tmp_path: Path) -> None:
    pack = tmp_path / "pack"
    shutil.copytree(READY_PACK, pack)
    criteria = pack / "build-input" / "02-acceptance-criteria.md"
    criteria.write_text(
        criteria.read_text(encoding="utf-8") + "| AC-004 | A fourth criterion. | BR-01 |\n",
        encoding="utf-8",
    )
    code, out, _ = _check("--config", config, str(pack))
    assert code == 0
    assert out.strip().splitlines() == [
        "READY",
        FINDINGS_HEADER,
        "- STUCK-MISSING-INFO AC-004: no task in the plan covers it",
    ]
