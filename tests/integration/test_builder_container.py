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


def test_glob_and_grep_use_ripgrep_and_end_near_root() -> None:
    # Decision 0109 (FT-01 run 6): without rg the SDK falls back to Python's recursive
    # glob, which follows folder links and walked /proc for ever from a pattern near "/".
    script = (
        "from openhands.tools.utils import _check_ripgrep_available as rg\n"
        "from openhands.tools.glob.impl import GlobExecutor\n"
        "assert rg(), 'ripgrep missing'\n"
        "e = GlobExecutor(working_dir='/workspace')\n"
        "assert e._ripgrep_available\n"
        "files, _ = e._execute_with_ripgrep('**/*.json', __import__('pathlib').Path('/'))\n"
        "print('ok', len(files))\n"
    )
    result = subprocess.run(
        _docker_run(builder_image.PYTHON, "-c", script),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.startswith("ok")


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
        _docker_run(builder_image.PYTHON, "-c", script), capture_output=True, text=True, check=True
    )

    assert result.stdout.split() == [builder_image.PYTHON, "1.62.0", "1.62.0", "2.3.0"]


def test_sessions_see_the_app_test_tools_first() -> None:
    # Decision 0081: the agent's python, pytest, ruff, and mypy are the app tools.
    result = _sh(
        "for t in python pytest ruff mypy; do command -v $t; done; python -m pytest --version; "
        "python -c 'import openhands' 2>&1 | tail -1"
    )
    lines = result.stdout.split()
    assert lines[:4] == [
        f"{builder_image.APP_TOOLS_BIN}/{tool}" for tool in ("python", "pytest", "ruff", "mypy")
    ]
    assert "pytest 9.2.0" in result.stdout
    # The app tools hold no factory code: the agent's python cannot import the runtime.
    assert "No module named 'openhands'" in result.stdout + result.stderr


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


# --------------------------------------------------------------------------- guards (E1-S5-T2)

#: Runs inside the container: real Linux symlinks, the SDK's HookManager, and the hook
#: commands of ``guard_hook_config()`` with the image's default paths, under /bin/sh.
_GUARD_PROBE = r"""
import json, os, time
from openhands.sdk.hooks.manager import HookManager
from factory.agents.guards import guard_hook_config

os.makedirs("/workspace/src/domain", exist_ok=True)
os.makedirs("/workspace/tests", exist_ok=True)
os.symlink("/etc", "/workspace/src/domain/new.py")
os.symlink("/workspace/tests", "/workspace/src/domain/t")
os.symlink("/pack/..", "/workspace/up")

def term(command):
    return {"command": command, "is_input": False, "timeout": None, "reset": False}

def edit(path):
    return {"command": "create", "path": path, "file_text": "x", "old_str": None,
            "new_str": None, "insert_line": None, "view_range": None}

cases = {
    "plan-file": ("file_editor", edit("/workspace/src/domain/a.py")),
    "symlink-escape": ("file_editor", edit("/workspace/src/domain/new.py")),
    "symlink-into-tests": ("file_editor", edit("/workspace/src/domain/t/test_x.py")),
    "dotdot-escape": ("terminal", term("echo x > src/../../etc/x")),
    "pip-install": ("terminal", term("pip install requests")),
    "curl-out": ("terminal", term("curl https://example.com")),
    "curl-proxy": ("terminal", term("curl -s http://llm-proxy:4000/health/liveliness")),
    "read-env": ("terminal", term("cat .env")),
    "pytest": ("terminal", term("uv run pytest")),
    "ls": ("terminal", term("ls -la src")),
}
manager = HookManager(config=guard_hook_config(), working_dir="/workspace")
out = {}
for name, (tool, action) in cases.items():
    start = time.monotonic()
    allowed, results = manager.run_pre_tool_use(tool, action)
    out[name] = {
        "allowed": allowed,
        "reason": manager.get_blocking_reason(results),
        "codes": [r.exit_code for r in results],
        "seconds": round(time.monotonic() - start, 3),
    }
print(json.dumps(out))
"""


def test_guards_run_as_sdk_hooks_in_the_container(tmp_path: Path) -> None:
    from factory.agents.guard_checks import GuardPolicy
    from factory.agents.guards import write_policy

    bundle = tmp_path / "bundle"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    policy = GuardPolicy(
        editable=("src/domain/a.py", "src/domain/new.py"),
        tests_locked=True,
        block_test_runs=True,
        allowed_hosts=("llm-proxy", "pypi.org"),
    )
    write_policy(policy, bundle / "guard-policy.json")
    command = _docker_run(
        builder_image.PYTHON,
        "-",
        mounts=(
            _bind(workspace, builder_image.WORKSPACE, readonly=False),
            _bind(bundle, builder_image.BUNDLE, readonly=True),
        ),
        interactive=True,
    )
    env = {**os.environ, "OPENHANDS_SUPPRESS_BANNER": "1"}
    result = subprocess.run(
        command,
        input=_GUARD_PROBE,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    out: dict[str, Any] = __import__("json").loads(result.stdout.strip().splitlines()[-1])

    allowed = {name for name, case in out.items() if case["allowed"]}
    assert allowed == {"plan-file", "curl-proxy", "ls"}, out
    assert out["symlink-escape"]["reason"].startswith("[guard_edit] edit blocked:")
    assert "outside the workspace" in out["symlink-escape"]["reason"]
    assert "locked test path" in out["symlink-into-tests"]["reason"]
    assert "outside the workspace" in out["dotdot-escape"]["reason"]
    assert out["pip-install"]["reason"].startswith("[guard_package]")
    assert out["curl-out"]["reason"].startswith("[guard_network]")
    assert out["read-env"]["reason"].startswith("[guard_secrets]")
    assert out["pytest"]["reason"].startswith("[guard_tests_run]")
    assert out["pip-install"]["codes"][-1] == 2
    # The policy is in the read-only bundle mount, so the agent cannot loosen it.
    tamper = _sh(f"echo '{{}}' > {builder_image.GUARD_POLICY}")
    assert tamper.returncode != 0


# --- the test runner in the image (E1-S6-T1, decision 0033) ------------------------------


class _ImageExecutor:
    """``DockerExecutor`` with the image under test in place of ``builder_image.IMAGE``."""

    def run(self, command: Any) -> Any:
        import dataclasses

        from factory.rpi.test_runner import DockerExecutor

        assert IMAGE is not None
        return DockerExecutor().run(dataclasses.replace(command, image=IMAGE))


def _runner_config(tmp_path: Path, test_runner: dict[str, Any]) -> Any:
    import yaml

    from factory.config import load_config

    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(origin)], check=True)
    data = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "factory.yaml.example").read_text(encoding="utf-8")
    )
    # A space in the host path, as in a Windows checkout under "D:\repos\sofware factory".
    data |= {
        "workspace_root": str(tmp_path / "work space"),
        "pack_path": str(READY_PACK),
        "app_repo": str(origin),
        "test_runner": test_runner,
    }
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    env = {"LLM_PROXY_URL": "http://x", "LLM_PROXY_ADMIN_KEY": "k", "DATABASE_URL": "sqlite://"}
    return load_config(path, environ=env)


def test_test_runner_runs_in_the_image(tmp_path: Path) -> None:
    from factory.graph.worktree import create_worktree, ensure_app_clone, snapshot_pack
    from factory.jira.plan_loader import Task, TestId
    from factory.rpi.test_runner import run_task_tests

    config = _runner_config(
        tmp_path,
        {
            "test_command": "grep -rl {name} tests && echo 'tests ran'",
            "tests_ran_regex": "^tests ran$",
            "checks": {
                # /pack is readable but read-only.
                "lint": "test -r /pack/build-input/00-manifest.md && ! touch /pack/x 2>/dev/null",
                # Non-root, read-only root filesystem, no secrets in the environment.
                "typecheck": 'test "$(id -un)" = builder && ! touch /x 2>/dev/null'
                " && ! env | grep -q -e DATABASE_URL -e PROXY_ADMIN",
                # /workspace, HOME, and /tmp are writable.
                "build": "touch /workspace/build-ok $HOME/h /tmp/t && ls /pack/build-input",
            },
            "timeout_seconds": 60,
        },
    )
    ensure_app_clone(config)
    worktree = create_worktree("run-1", "PROJ-2", config, summary="Cache pages")
    (worktree / "tests").mkdir()
    (worktree / "tests" / "cache.rs").write_text("fn ac_001__unit__fresh() {}\n", encoding="utf-8")
    snapshot = snapshot_pack(READY_PACK, config)
    task = Task(
        key="PROJ-3", id="1", summary="s", story_key="PROJ-2", layer=None, risk=None,
        files=(), ac_ids=("AC-001",), br_ids=(),
        test_ids=(TestId("AC-001", "unit"), TestId("AC-002")), depends_on=(), checklist=(),
    )  # fmt: skip
    result = run_task_tests(
        task, config, run_id="run-1", worktree=worktree, pack_snapshot=snapshot,
        label="baseline", executor=_ImageExecutor(),
    )  # fmt: skip
    log = result.log_path.read_text(encoding="utf-8")
    assert result.checks == {"lint": "pass", "typecheck": "pass", "build": "pass"}, log
    assert result.tests == {"@AC-001:unit": "pass", "@AC-002": "fail"}, log
    assert (worktree / "build-ok").exists()
    assert "tests/cache.rs" in log and "00-manifest.md" in log
    assert result.log_relpath == "runs/run-1/logs/PROJ-2/PROJ-3.baseline.log"


def test_test_runner_timeout_removes_the_container(tmp_path: Path) -> None:
    from factory.rpi.test_runner import ContainerCommand, Mount

    (tmp_path / "wt").mkdir()
    command = ContainerCommand(
        image=builder_image.IMAGE,
        mounts=(Mount(tmp_path / "wt", builder_image.WORKSPACE, read_only=False),),
        script="echo started; sleep 60",
        network="none",
        timeout_seconds=5,
    )
    out = _ImageExecutor().run(command)
    assert out.timed_out and out.exit_code is None
    left = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "name=factory-test-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert left.stdout.strip() == ""
