"""The builder image (E1-S5-T1, decisions 0026, 0029, 0031).

Opt-in: build the image, then set ``FACTORY_TEST_BUILDER_IMAGE`` to its tag::

    docker build -f containers/builder/Dockerfile -t factory-builder .
    export FACTORY_TEST_BUILDER_IMAGE=factory-builder
    uv run pytest tests/integration/test_builder_container.py

Every container runs with ``--network none``. The pack is mounted the way §7.13 does it: a
snapshot holding only ``build-input/``, read-only at ``/pack``.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp_types import CallToolResult

from factory.agents import builder_image
from factory.escalation.questions import read_question_file
from factory.spec import build_spec_index

IMAGE = os.environ.get("FACTORY_TEST_BUILDER_IMAGE")
READY_PACK = Path(__file__).resolve().parents[1] / "fixtures" / "ready-pack"

pytestmark = pytest.mark.skipif(
    not IMAGE or shutil.which("docker") is None,
    reason="FACTORY_TEST_BUILDER_IMAGE not set (or docker not on PATH)",
)


def _docker_run(*args: str, mounts: tuple[str, ...] = (), interactive: bool = False) -> list[str]:
    assert IMAGE is not None
    cmd = ["docker", "run", "--rm", "--network", "none"]
    if interactive:
        cmd.append("-i")
    for mount in mounts:
        cmd += ["--mount", mount]
    return [*cmd, IMAGE, *args]


def _sh(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _docker_run("sh", "-c", script), capture_output=True, text=True, timeout=120, check=False
    )


def _bind(source: Path, target: str, *, readonly: bool) -> str:
    return f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    # A snapshot of build-input/ only; the fixture's holdout/ is never copied.
    snapshot = tmp_path / "pack"
    shutil.copytree(READY_PACK / "build-input", snapshot / "build-input")
    return snapshot


def test_versions() -> None:
    python = subprocess.run(_docker_run("python", "--version"), capture_output=True, text=True)
    node = subprocess.run(_docker_run("node", "--version"), capture_output=True, text=True)

    assert python.stdout.startswith("Python 3.12.")
    assert node.stdout.startswith("v24.")


def test_runs_as_non_root_builder_in_workspace() -> None:
    result = _sh("id -u; id -un; pwd")

    uid, name, cwd = result.stdout.split()
    assert uid != "0"
    assert name == builder_image.USER
    assert cwd == builder_image.WORKSPACE


def test_installed_runtime_matches_the_lock() -> None:
    script = (
        "import importlib.metadata as m, sys; "
        "print(sys.executable, m.version('openhands-sdk'), m.version('openhands-tools'), "
        "m.version('mcp'))"
    )
    result = subprocess.run(
        _docker_run("python", "-c", script), capture_output=True, text=True, check=True
    )

    assert result.stdout.split() == [builder_image.PYTHON, "1.62.0", "1.62.0", "2.3.0"]


def test_runtime_and_guards_are_read_only_to_the_agent() -> None:
    targets = [
        builder_image.HOOKS,
        "/opt/factory/.venv/bin",
        "/opt/factory/.venv/lib/python3.12/site-packages/openhands",
        "/opt/factory/.venv/lib/python3.12/site-packages/factory",
        builder_image.PACK,
        builder_image.BUNDLE,
    ]
    script = "; ".join(f"touch {t}/probe 2>/dev/null && echo WRITABLE {t}" for t in targets)
    script += f"; touch {builder_image.WORKSPACE}/ok {builder_image.QUESTIONS}/ok && echo rw-ok"

    result = _sh(script)

    assert "WRITABLE" not in result.stdout
    assert result.stdout.strip() == "rw-ok"


def test_no_secrets_in_the_image_environment() -> None:
    result = _sh("env")

    for name in ("DATABASE_URL", "ANTHROPIC_API_KEY", "LLM_PROXY_ADMIN_KEY"):
        assert name not in result.stdout


def _serve(pack: Path, questions: Path) -> StdioServerParameters:
    entry = builder_image.spec_server_config()["spec"]
    mounts = (
        _bind(pack, builder_image.PACK, readonly=True),
        _bind(questions, builder_image.QUESTIONS, readonly=False),
    )
    command = _docker_run(entry["command"], *entry["args"], mounts=mounts, interactive=True)
    return StdioServerParameters(command=command[0], args=command[1:])


def test_spec_server_runs_in_the_container(pack: Path, tmp_path: Path) -> None:
    questions = tmp_path / "questions"
    questions.mkdir()
    asked_with: dict[str, Any] = {
        "code": "STUCK-MISSING-INFO",
        "ids": ["BR-01"],
        "question": "Does the 80-character limit count bytes or characters?",
        "options": ["Characters", "Bytes"],
    }

    async def go() -> tuple[CallToolResult, CallToolResult]:
        async with Client(_serve(pack, questions)) as client:
            rule = await client.call_tool("get_rule", {"id": "BR-01"})
            asked = await client.call_tool("raise_question", asked_with)
            return rule, asked

    rule, asked = asyncio.run(go())

    # Same exact text as the host's index of the same snapshot.
    assert rule.structured_content is not None
    assert rule.structured_content["text"] == build_spec_index(pack).get_by_id("BR-01").text
    # The question file lands in the mounted questions directory and reads back.
    assert asked.structured_content is not None
    (written,) = questions.glob("*.json")
    raised = read_question_file(written)
    assert str(raised.escalation_id) == asked.structured_content["escalation_id"]
    assert raised.question.ids == ("BR-01",)
