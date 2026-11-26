"""The holdout test writer's session in the real verifier image (E4-S2-T1, decision 0087).

Opt-in: build both images, then set ``FACTORY_TEST_VERIFIER_IMAGE`` to the verifier tag::

    docker build -f containers/builder/Dockerfile -t factory-builder .
    docker build -t factory-verifier containers/verifier/
    export FACTORY_TEST_VERIFIER_IMAGE=factory-verifier
    uv run pytest tests/integration/test_verifier_container.py

The scripted session runs the image's own ``main`` with ``factory.release.verifier.serve``
and an SDK ``TestLLM`` in place of the proxy, so no model is called. Everything else is
real: ``VerifierContainerExecutor``'s mounts and ``docker run`` arguments, the writer's
tools, and the verifier guard hook reading the staged policy. It runs with
``--network none``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from factory.agents import verifier_image
from factory.agents.container_executor import SubprocessDocker
from factory.agents.openhands_runner import ExecutionRequest, LlmSettings
from factory.config import FactoryConfig, load_config
from factory.db.models import Role, SessionStatus
from factory.graph.worktree import snapshot_holdout, snapshot_pack
from factory.release.verifier import (
    HOLDOUT_TASK,
    HoldoutTestReport,
    VerifierContainerExecutor,
    holdout_tests_dir,
    stage_api_contract,
    writer_dir,
)
from factory.spec.index import build_spec_index

IMAGE = os.environ.get("FACTORY_TEST_VERIFIER_IMAGE")
ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "tests" / "fixtures" / "smoke-pack"
RUN = "7d0f5b3e-2a4c-4b8e-9f61-0c2d3e4f5a6b"
KEY = "sk-session-verifier-test"

pytestmark = pytest.mark.skipif(
    not IMAGE or shutil.which("docker") is None,
    reason="FACTORY_TEST_VERIFIER_IMAGE not set (or docker not on PATH)",
)

SCRIPTED_MAIN = """
import json, sys
from openhands.sdk.llm import Message, MessageToolCall, TextContent
from openhands.sdk.testing import TestLLM
from factory.agents import container_executor
from factory.release import verifier

def call(i, name, arguments):
    return Message(role="assistant", content=[TextContent(text="")], tool_calls=[
        MessageToolCall(id=f"c{i}", name=name, arguments=json.dumps(arguments),
                        origin="completion")])

script = [call(i, n, a) for i, (n, a) in enumerate(json.loads(sys.argv[1]))]

def scripted(settings):
    return TestLLM.from_messages(script, usage_id=settings.usage_id)

raise SystemExit(container_executor.main(llm_factory=scripted, serve_with=verifier.serve))
"""

TEST_FILE = "import os\n\n\ndef test_hs_01_lowest_value() -> None:\n    assert os.environ\n"
REPORT = {
    "scenarios": [
        {
            "hs_id": "HS-01",
            "ac_ids": ["AC-003"],
            "tests": [{"file": "test_conversion.py", "name": "test_hs_01_lowest_value"}],
        }
    ]
}


def _view(path: str) -> dict[str, Any]:
    return {"command": "view", "path": path}


SCRIPT: list[tuple[str, dict[str, Any]]] = [
    ("file_editor", _view("/holdout/hidden-scenarios.md")),
    ("glob", {"pattern": "*.json", "path": "/api-contract"}),
    ("file_editor", _view("/bundle/bundle-1.json")),
    ("file_editor", _view("/bundle/guard-policy.json")),
    ("file_editor", _view("/etc/passwd")),
    ("grep", {"pattern": "def", "path": "/opt/factory"}),
    (
        "file_editor",
        {"command": "create", "path": "/verifier/tests/test_conversion.py", "file_text": TEST_FILE},
    ),
    ("file_editor", {"command": "create", "path": "/tmp/copy.md", "file_text": "x\n"}),
    ("finish", {"message": "done", "output": REPORT, "agentNotes": {"summary": "one test"}}),
]


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    env = {
        "LLM_PROXY_URL": "http://localhost:4000",
        "LLM_PROXY_ADMIN_KEY": "sk-admin-unused",
        "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
    }
    base = load_config(ROOT / "factory.yaml.example", environ=env)
    pack = tmp_path / "pack"
    shutil.copytree(SMOKE / "build-input", pack / "build-input")
    shutil.copytree(SMOKE / "holdout", pack / "holdout")
    return base.model_copy(update={"workspace_root": tmp_path / "ws", "pack_path": pack})


def _stage(config: FactoryConfig) -> tuple[str, Path]:
    snapshot = snapshot_pack(config.pack_path, config)
    snapshot_holdout(config.pack_path, config)
    stage_api_contract(config, RUN, snapshot, build_spec_index(snapshot))
    holdout_tests_dir(config, RUN).mkdir(parents=True)
    bundle = writer_dir(config, RUN) / "bundle-1.json"
    bundle.parent.mkdir(parents=True)
    bundle.write_text('{"scenarios": {"ids": ["HS-01"]}}\n', encoding="utf-8")
    return snapshot.name, bundle


def _request(bundle: Path) -> ExecutionRequest:
    return ExecutionRequest(
        role=Role.HOLDOUT_TEST_WRITER,
        task_id=HOLDOUT_TASK,
        instruction="Write the holdout tests.\nContext bundle: /bundle/bundle-1.json",
        llm=LlmSettings(
            model="litellm_proxy/claude-sonnet-5-5",
            base_url="http://llm-proxy:4000",
            api_key=SecretStr(KEY),
            effort="medium",
            usage_id="factory/holdout/1",
        ),
        max_turns=20,
        max_budget_usd=0.5,
        output_schema=HoldoutTestReport,
        context_fraction=0.5,
        bundle_path=bundle,
    )


def test_the_writer_reads_only_holdout_and_the_contract_and_writes_only_its_tests(
    config: FactoryConfig,
) -> None:
    sha, bundle = _stage(config)
    assert IMAGE is not None
    command = [verifier_image.PYTHON, "-I", "-c", SCRIPTED_MAIN, json.dumps(SCRIPT)]
    executor = VerifierContainerExecutor(
        config,
        run_id=RUN,
        pack_sha=sha,
        image=IMAGE,
        network="none",
        timeout_seconds=300,
        docker=SubprocessDocker(),
        command=command,
    )
    session = executor.prepare(_request(bundle))
    args = executor.docker_args(session)
    assert "/workspace" not in " ".join(args)

    outcome = executor.execute(_request(bundle))

    assert outcome.status == SessionStatus.DONE, outcome.error_detail
    assert outcome.structured_output == REPORT
    tools = [(c["tool"], c["status"]) for c in outcome.tool_calls]
    assert [t for t, _ in tools] == [t for t, _ in SCRIPT]
    assert tools[0] == ("file_editor", "ok") and tools[1] == ("glob", "ok")
    blocked = [(b["guard"], b["rule"], b["paths"]) for b in outcome.guard_blocks]
    assert blocked == [
        ("verifier", "read-outside", ["/bundle/guard-policy.json"]),
        ("verifier", "read-outside", ["/etc/passwd"]),
        ("verifier", "read-outside", ["/opt/factory"]),
        ("verifier", "write-outside", ["/tmp/copy.md"]),
    ]
    tests = holdout_tests_dir(config, RUN)
    assert sorted(p.name for p in tests.iterdir()) == ["test_conversion.py"]
    assert (tests / "test_conversion.py").read_text(encoding="utf-8") == TEST_FILE
    logs = list((config.verifier_dir(RUN) / "logs").glob("*.log"))
    assert logs and all(KEY not in log.read_text(encoding="utf-8") for log in logs)
    assert not config.runs_dir(RUN).exists()


def test_the_image_runs_as_the_verifier_user_with_no_worktree_folder() -> None:
    assert IMAGE is not None
    probe = "id -un; id -u; test -d /holdout; test -d /api-contract; test ! -e /workspace; echo ok"
    done = subprocess.run(
        ["docker", "run", "--rm", IMAGE, "sh", "-c", probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["verifier", "10002", "ok"]


# --- running the holdout tests (E4-S2-T2, decision 0088) ----------------------------------

HOLDOUT_TESTS = {
    "test_values.py": (
        "import os\n\n\n"
        "def test_hs_01_reads_the_address() -> None:\n"
        "    assert os.environ['STAGING_URL'] == 'http://staging.invalid'\n\n\n"
        "def test_hs_02_compares() -> None:\n"
        "    actual = round(-273.15 * 9 / 5 + 32, 1)\n"
        "    assert actual == -459.6\n"
    ),
    "test_net.py": (
        "import urllib.request\n\n\n"
        "def test_hs_03_no_route() -> None:\n"
        "    urllib.request.urlopen('http://staging.invalid/', timeout=3)\n"
    ),
}


def test_the_holdout_tests_run_in_the_image_and_report_ids_expected_actual(
    tmp_path: Path,
) -> None:
    from factory.release.verifier import (
        MAP_FORMAT,
        DockerScenarioExecutor,
        ScenarioResult,
        run_hidden_scenarios,
    )

    assert IMAGE is not None
    root = tmp_path / "verifier" / RUN
    tests = root / "tests"
    tests.mkdir(parents=True)
    for name, text in HOLDOUT_TESTS.items():
        (tests / name).write_text(text, encoding="utf-8", newline="\n")
    scenarios = {
        "HS-01": ("test_values.py", "test_hs_01_reads_the_address"),
        "HS-02": ("test_values.py", "test_hs_02_compares"),
        "HS-03": ("test_net.py", "test_hs_03_no_route"),
    }
    hs_map = {
        "format": MAP_FORMAT,
        "scenarios": {
            hs: {"acs": ["AC-001"], "tests": [{"file": f, "name": n}]}
            for hs, (f, n) in scenarios.items()
        },
    }
    (root / "hs_to_ac_map.json").write_text(json.dumps(hs_map), encoding="utf-8")
    results = run_hidden_scenarios(
        tests,
        root / "hs_to_ac_map.json",
        results_dir=root / "scenarios" / "itest",
        staging_url="http://staging.invalid",
        network="none",
        executor=DockerScenarioExecutor(),
        image=IMAGE,
        timeout_seconds=300,
    )
    assert results[0] == ScenarioResult("HS-01", "passed", "passed", True)
    assert results[1] == ScenarioResult("HS-02", "-459.6", "-459.7", False)
    assert results[2].passed is False
    assert results[2].expected == "passed"
    assert results[2].actual.startswith("failed: ")
    # The tests folder was read-only: no bytecode or cache was written into it.
    assert sorted(p.name for p in tests.iterdir()) == sorted(HOLDOUT_TESTS)
