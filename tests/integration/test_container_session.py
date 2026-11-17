"""One agent session in the real builder image (E3-S7-T3, decision 0073).

Opt-in: build the image, then set ``FACTORY_TEST_BUILDER_IMAGE`` to its tag::

    docker build -f containers/builder/Dockerfile -t factory-builder .
    export FACTORY_TEST_BUILDER_IMAGE=factory-builder
    uv run pytest tests/integration/test_container_session.py

The scripted session runs ``container_executor.main`` with an SDK ``TestLLM`` in place of
the proxy, so no model is called and nothing is spent. Everything else is the real thing:
``BuilderContainerExecutor``'s ``docker run`` arguments and mounts, the role's tools, the
five guard hooks reading the staged policy, and the spec MCP server on the pack snapshot.
The scripted session runs with ``--network none``; the network test uses ``builder-net``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from factory.agents import builder_image
from factory.agents.container_executor import (
    BuilderContainerExecutor,
    DockerResult,
    SubprocessDocker,
    story_policy_for,
)
from factory.agents.fixer import FixReport
from factory.agents.openhands_runner import (
    ExecutionRequest,
    LlmSettings,
    SessionTimeoutError,
)
from factory.config import FactoryConfig, load_config
from factory.db.models import Role, SessionStatus

IMAGE = os.environ.get("FACTORY_TEST_BUILDER_IMAGE")
ROOT = Path(__file__).resolve().parents[2]
READY_PACK = ROOT / "tests" / "fixtures" / "ready-pack"
KEY = "sk-session-integration-test"

pytestmark = pytest.mark.skipif(
    not IMAGE or shutil.which("docker") is None,
    reason="FACTORY_TEST_BUILDER_IMAGE not set (or docker not on PATH)",
)

#: Replaces the image's entrypoint for the scripted session: the same ``main``, with a
#: ``TestLLM`` that plays the tool calls given as JSON in ``argv[1]``.
SCRIPTED_MAIN = """
import json, sys
from openhands.sdk.llm import Message, MessageToolCall, TextContent
from openhands.sdk.testing import TestLLM
from factory.agents import container_executor

def call(i, name, arguments):
    return Message(role="assistant", content=[TextContent(text="")], tool_calls=[
        MessageToolCall(id=f"c{i}", name=name, arguments=json.dumps(arguments),
                        origin="completion")])

script = [call(i, n, a) for i, (n, a) in enumerate(json.loads(sys.argv[1]))]

def scripted(settings):
    # Runs inside main(), so this stdout write must land in stderr, not in the outcome.
    print("noise on stdout goes to stderr")
    return TestLLM.from_messages(script, usage_id=settings.usage_id)

raise SystemExit(container_executor.main(llm_factory=scripted))
"""

FINISH = {
    "output": {"answers": [{"finding": "R1-F1", "cites": ["BR-01"], "change": "src/app.py"}]},
    "agentNotes": {"summary": "added src/app.py"},
}


def _editor_create(path: str, text: str) -> dict[str, Any]:
    return {"command": "create", "path": path, "file_text": text}


SCRIPT: list[tuple[str, dict[str, Any]]] = [
    ("file_editor", _editor_create("/workspace/src/app.py", "VALUE = 1\n")),
    ("file_editor", _editor_create("/workspace/other.py", "NOT = 'in the plan'\n")),
    ("terminal", {"command": "cat /workspace/src/app.py"}),
    ("get_rule", {"id": "BR-01"}),
    # ``message`` is the SDK's own finish argument; the schema's fields sit beside it.
    ("finish", {"message": "done", **FINISH}),
]


class RecordingDocker(SubprocessDocker):
    """The real ``docker`` CLI, remembering each container's name."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def run(self, args: Sequence[str], stdin: bytes, timeout: float) -> DockerResult:
        self.names.append(args[list(args).index("--name") + 1])
        return super().run(args, stdin, timeout)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    env = {
        "LLM_PROXY_URL": "http://localhost:4000",
        "LLM_PROXY_ADMIN_KEY": "sk-admin-unused",
        "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
    }
    base = load_config(ROOT / "factory.yaml.example", environ=env)
    return base.model_copy(update={"workspace_root": tmp_path / "ws"})


@pytest.fixture
def story(tmp_path: Path) -> tuple[Path, Path, Path]:
    worktree = tmp_path / "worktree"
    (worktree / "src").mkdir(parents=True)
    pack = tmp_path / "pack"
    shutil.copytree(READY_PACK / "build-input", pack / "build-input")
    bundle = tmp_path / "bundles" / "T-1.fix-1.json"
    bundle.parent.mkdir()
    # A fix bundle: the guard policy's editable files come from its ``editable_files``.
    bundle.write_text(
        '{"findings": ["R1-F1"], "editable_files": ["src/app.py"]}\n', encoding="utf-8"
    )
    return worktree, pack, bundle


def _executor(
    config: FactoryConfig,
    story: tuple[Path, Path, Path],
    docker: RecordingDocker,
    command: Sequence[str],
    *,
    network: str = "none",
    timeout: float = 300,
) -> BuilderContainerExecutor:
    worktree, pack, _ = story
    assert IMAGE is not None
    return BuilderContainerExecutor(
        config,
        run_id="run1",
        story_key="S-1",
        worktree=worktree,
        pack_snapshot=pack,
        policy_for=story_policy_for(config, run_id="run1", story_key="S-1"),
        image=IMAGE,
        network=network,
        timeout_seconds=timeout,
        docker=docker,
        command=command,
    )


def _request(bundle: Path) -> ExecutionRequest:
    return ExecutionRequest(
        role=Role.FIX,
        task_id="T-1",
        instruction="Fix the findings.\nContext bundle: /bundle/T-1.fix-1.json",
        llm=LlmSettings(
            model="litellm_proxy/claude-haiku-5-5",
            base_url="http://llm-proxy:4000",
            api_key=SecretStr(KEY),
            effort="low",
            usage_id="factory/run1/T-1/fix/1",
        ),
        max_turns=20,
        max_budget_usd=0.5,
        output_schema=FixReport,
        context_fraction=0.5,
        bundle_path=bundle,
    )


def _containers(name: str) -> str:
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name={name}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return listed.stdout.strip()


def test_a_scripted_session_runs_in_the_image_and_returns_its_outcome(
    config: FactoryConfig, story: tuple[Path, Path, Path]
) -> None:
    worktree, _, bundle = story
    docker = RecordingDocker()
    command = [builder_image.PYTHON, "-I", "-c", SCRIPTED_MAIN, json.dumps(SCRIPT)]
    executor = _executor(config, story, docker, command)

    outcome = executor.execute(_request(bundle))

    assert outcome.status == SessionStatus.DONE, outcome.error_detail
    assert outcome.structured_output == FINISH["output"]
    assert outcome.agent_notes["summary"] == "added src/app.py"
    tools = [(c["tool"], c["status"]) for c in outcome.tool_calls]
    assert [t for t, _ in tools] == ["file_editor", "file_editor", "terminal", "get_rule", "finish"]
    # The spec MCP server answered from /pack.
    assert tools[3] == ("get_rule", "ok")
    # The edit guard read the staged policy and blocked the file outside the plan.
    (block,) = outcome.guard_blocks
    assert block["guard"] == "edit" and "other.py" in json.dumps(block)
    assert (worktree / "src" / "app.py").read_text() == "VALUE = 1\n"
    assert not (worktree / "other.py").exists()
    assert sorted(p.name for p in worktree.iterdir()) == ["src"]
    # The container is gone, and its log holds no session key.
    (name,) = docker.names
    assert _containers(name) == ""
    log = (config.logs_dir("run1") / "sessions" / f"{name}.log").read_text(encoding="utf-8")
    assert "noise on stdout goes to stderr" in log
    assert KEY not in log


def test_the_session_key_is_not_in_the_containers_environment(
    config: FactoryConfig, story: tuple[Path, Path, Path]
) -> None:
    probe = (
        "import os, sys; from factory.agents import container_executor as c; "
        "sys.stdin.buffer.read(); "
        "env = dict(os.environ); "
        "print(c.OUTCOME_MARKER + c.ExecutionOutcome(status='failed', "
        "error_detail=repr(sorted(env)) + repr(any('sk-' in v for v in env.values()))"
        ").model_dump_json())"
    )
    docker = RecordingDocker()
    executor = _executor(config, story, docker, [builder_image.PYTHON, "-I", "-c", probe])

    outcome = executor.execute(_request(story[2]))

    assert outcome.error_detail is not None
    assert outcome.error_detail.endswith("False")
    assert KEY not in outcome.error_detail


def test_a_hung_session_is_stopped_at_its_timeout_and_its_container_removed(
    config: FactoryConfig, story: tuple[Path, Path, Path]
) -> None:
    docker = RecordingDocker()
    executor = _executor(config, story, docker, ["sleep", "600"], timeout=5)

    with pytest.raises(SessionTimeoutError):
        executor.execute(_request(story[2]))

    (name,) = docker.names
    assert _containers(name) == ""


def _network_ready() -> bool:
    found = subprocess.run(
        ["docker", "network", "inspect", builder_image.NETWORK, "--format", "{{.Internal}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return found.returncode == 0 and found.stdout.strip() == "true"


@pytest.mark.skipif(not _network_ready(), reason="internal builder-net network not created")
def test_on_builder_net_the_proxy_is_reachable_and_the_internet_is_not(
    config: FactoryConfig, story: tuple[Path, Path, Path]
) -> None:
    probe = (
        "import sys, urllib.request; from factory.agents import container_executor as c\n"
        "sys.stdin.buffer.read()\n"
        "def reach(url):\n"
        "    try:\n"
        "        return urllib.request.urlopen(url, timeout=5).status\n"
        "    except Exception as e:\n"
        "        return type(e).__name__\n"
        "seen = {'proxy': reach('http://llm-proxy:4000/health/liveliness'),"
        " 'pypi': reach('https://pypi.org/simple/')}\n"
        "import json\n"
        "print(c.OUTCOME_MARKER + c.ExecutionOutcome(status='failed',"
        " error_detail=json.dumps(seen)).model_dump_json())\n"
    )
    docker = RecordingDocker()
    executor = _executor(
        config, story, docker, [builder_image.PYTHON, "-I", "-c", probe], network="builder-net"
    )

    outcome = executor.execute(_request(story[2]))

    assert outcome.error_detail is not None
    seen = json.loads(outcome.error_detail)
    if seen["proxy"] != 200:
        pytest.skip(f"llm-proxy is not running on builder-net: {seen['proxy']}")
    assert seen["pypi"] != 200
