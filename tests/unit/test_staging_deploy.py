"""Unit tests for factory.release.staging (brief §3 stage 7, §7.13; decision 0085).

Containers are mocked with :class:`FakeExecutor`, which records every
:class:`ContainerCommand` and answers from a script. Git runs for real on a local app
clone under ``tmp_path``.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from factory.agents import builder_image
from factory.config import ConfigError, FactoryConfig, load_config
from factory.release.staging import (
    CURRENT_FILE,
    STAGING_DEPLOYED_EVENT,
    STAGING_FAILED_EVENT,
    STAGING_SKIPPED_EVENT,
    StagingError,
    current_deploy,
    deploy_record_path,
    deploy_to_staging,
    read_deploy,
    staging_checkout_dir,
)
from factory.rpi.test_runner import ContainerCommand, ContainerOutput, Mount, docker_run_args

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key-0123456789",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
DIGEST_CMD = "cat build.digest"
STAGING: dict[str, Any] = {
    "digest_command": DIGEST_CMD,
    "steps": [
        {"name": "migrate", "command": "make migrate"},
        {"name": "deploy", "command": "make deploy"},
        {"name": "smoke", "command": "make smoke"},
    ],
    "image": "app-staging",
    "timeout_seconds": 120,
    "network": "staging-net",
    "env": ["SMTP_PASSWORD"],
}
SMTP_VALUE = "smtp-secret-value-42"
FIXED = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def make_config(tmp_path: Path, staging: dict[str, Any] | None = STAGING) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    if staging is None:
        data.pop("staging", None)
    else:
        data["staging"] = staging
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    return done.stdout.strip()


def commit_to_app(app: Path, files: dict[str, str], message: str = "change") -> str:
    for rel, text in files.items():
        path = app / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    git(app, "add", "-A")
    git(app, "commit", "-q", "-m", message)
    return git(app, "rev-parse", "HEAD")


def make_app(config: FactoryConfig) -> str:
    """An app clone with one commit on the default branch; returns the commit."""
    app = config.app_dir()
    app.mkdir(parents=True)
    git(app, "init", "-q", "-b", config.app_default_branch)
    return commit_to_app(app, {"build.digest": "sha256:aaa\n", "README.md": "app\n"}, "first")


class FakeExecutor:
    """Records commands. The digest command prints ``build.digest`` from the checkout,
    so the digest follows the committed file; ``answers`` override per script."""

    def __init__(self, answers: dict[str, ContainerOutput] | None = None) -> None:
        self.commands: list[ContainerCommand] = []
        self.answers = answers or {}

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        if command.script in self.answers:
            return self.answers[command.script]
        if command.script == DIGEST_CMD:
            text = (command.mounts[0].source / "build.digest").read_text(encoding="utf-8")
            return ContainerOutput(0, f"reading digest\n{text}")
        return ContainerOutput(0, f"{command.script}: ok\n")

    @property
    def scripts(self) -> list[str]:
        return [c.script for c in self.commands]


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, kind: str, message: str, data: dict[str, Any]) -> None:
        self.items.append((kind, message, data))

    @property
    def kinds(self) -> list[str]:
        return [kind for kind, _, _ in self.items]


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return make_config(tmp_path)


@pytest.fixture
def commit(config: FactoryConfig) -> str:
    return make_app(config)


def deploy(config: FactoryConfig, executor: FakeExecutor, **kwargs: Any) -> Any:
    kwargs.setdefault("environ", {"SMTP_PASSWORD": SMTP_VALUE})
    kwargs.setdefault("now", lambda: FIXED)
    return deploy_to_staging(config, run_id=RUN, executor=executor, **kwargs)


# --- running the steps -----------------------------------------------------------------


def test_runs_the_digest_then_every_step_in_order(config: FactoryConfig, commit: str) -> None:
    executor = FakeExecutor()
    result = deploy(config, executor)
    assert executor.scripts == [DIGEST_CMD, "make migrate", "make deploy", "make smoke"]
    assert result.passed and result.status == "deployed" and not result.reused
    assert result.deploy == 1
    assert result.commit == commit
    assert result.digest == "sha256:aaa"
    assert result.digest_source == "command"
    assert [(s.name, s.result, s.exit_code) for s in result.steps] == [
        ("migrate", "pass", 0),
        ("deploy", "pass", 0),
        ("smoke", "pass", 0),
    ]


def test_each_step_runs_in_its_own_staging_container(config: FactoryConfig, commit: str) -> None:
    executor = FakeExecutor()
    deploy(config, executor)
    checkout = staging_checkout_dir(config, RUN)
    for command in executor.commands:
        assert command.image == "app-staging"
        assert command.network == "staging-net"
        assert command.timeout_seconds == 120
        assert command.env_names == ("SMTP_PASSWORD",)
        assert command.mounts == (Mount(checkout, builder_image.WORKSPACE, read_only=False),)
        assert command.workdir == builder_image.WORKSPACE
    assert git(checkout, "rev-parse", "HEAD") == commit
    # A standalone clone: its .git is a folder, so git works inside the container.
    assert (checkout / ".git").is_dir()


def test_docker_args_pass_staging_variables_by_name_only(tmp_path: Path) -> None:
    command = ContainerCommand(
        image="app-staging",
        mounts=(Mount(tmp_path, "/workspace", False),),
        script="make deploy",
        network="staging-net",
        timeout_seconds=10,
        env_names=("SMTP_PASSWORD",),
    )
    args = docker_run_args(command, "factory-staging-x")
    envs = [args[i + 1] for i, a in enumerate(args) if a == "--env"]
    assert envs == [f"PATH={builder_image.TEST_RUN_PATH}", "SMTP_PASSWORD"]
    assert "--network" in args and args[args.index("--network") + 1] == "staging-net"
    assert not any("docker.sock" in a for a in args)


def test_given_digest_skips_the_digest_command(config: FactoryConfig, commit: str) -> None:
    executor = FakeExecutor()
    result = deploy(config, executor, image_digest="sha256:given")
    assert executor.scripts == ["make migrate", "make deploy", "make smoke"]
    assert result.digest == "sha256:given" and result.digest_source == "given"


def test_deploys_the_given_commit(config: FactoryConfig, commit: str) -> None:
    newer = commit_to_app(config.app_dir(), {"build.digest": "sha256:bbb\n"})
    executor = FakeExecutor()
    result = deploy(config, executor, commit=commit)
    assert result.commit == commit and result.digest == "sha256:aaa"
    assert newer != commit


# --- records ---------------------------------------------------------------------------


def test_results_are_recorded_under_reports_staging(config: FactoryConfig, commit: str) -> None:
    result = deploy(config, FakeExecutor())
    folder = config.workspace_root / "runs" / RUN / "reports" / "staging"
    assert config.staging_dir(RUN) == folder
    assert result.record_path == folder / "deploy-1.json" == deploy_record_path(config, RUN, 1)
    assert result.log_path == folder / "deploy-1.log"
    data = json.loads(result.record_path.read_text(encoding="utf-8"))
    assert data == result.to_json()
    assert data["schema"] == "factory-staging-deploy/1"
    assert data["runId"] == RUN and data["commit"] == commit and data["log"] == "deploy-1.log"
    assert data["startedAt"] == data["finishedAt"] == FIXED.isoformat()
    assert (folder / CURRENT_FILE).read_text(encoding="utf-8") == result.record_path.read_text(
        encoding="utf-8"
    )
    log = result.log_path.read_text(encoding="utf-8")
    for name in ("digest", "migrate", "deploy", "smoke"):
        assert f"=== step {name}:" in log
    assert b"\r\n" not in result.record_path.read_bytes()


def test_read_deploy_round_trips(config: FactoryConfig, commit: str) -> None:
    result = deploy(config, FakeExecutor())
    assert read_deploy(result.record_path) == result
    current = current_deploy(config, RUN)
    assert current is not None and current.record_path == result.record_path


def test_log_is_scrubbed_of_staging_values(config: FactoryConfig, commit: str) -> None:
    leak = ContainerOutput(0, f"connecting with {SMTP_VALUE} and admin-key-0123456789\n")
    result = deploy(config, FakeExecutor({"make deploy": leak}))
    log = result.log_path.read_text(encoding="utf-8")
    assert SMTP_VALUE not in log
    assert "admin-key-0123456789" not in log
    assert SMTP_VALUE not in result.record_path.read_text(encoding="utf-8")


# --- failures --------------------------------------------------------------------------


def test_a_failed_step_halts_the_later_steps(config: FactoryConfig, commit: str) -> None:
    executor = FakeExecutor({"make deploy": ContainerOutput(3, "boom\n")})
    events = Events()
    result = deploy(config, executor, on_event=events)
    assert executor.scripts == [DIGEST_CMD, "make migrate", "make deploy"]
    assert not result.passed and result.status == "failed"
    assert result.failed_step == "deploy"
    assert [(s.name, s.result, s.exit_code) for s in result.steps] == [
        ("migrate", "pass", 0),
        ("deploy", "fail", 3),
        ("smoke", "skipped", None),
    ]
    assert result.record_path.is_file()
    assert current_deploy(config, RUN) is None
    assert "=== step smoke: skipped" in result.log_path.read_text(encoding="utf-8")
    assert events.kinds == [STAGING_FAILED_EVENT]
    assert events.items[0][2]["failedStep"] == "deploy"


def test_a_timed_out_step_fails(config: FactoryConfig, commit: str) -> None:
    timeout = ContainerOutput(None, "partial\n", timed_out=True)
    result = deploy(config, FakeExecutor({"make migrate": timeout}))
    assert result.failed_step == "migrate"
    migrate = result.steps[0]
    assert migrate.timed_out and migrate.exit_code is None
    assert [s.result for s in result.steps[1:]] == ["skipped", "skipped"]


def test_a_failed_deploy_is_retried_on_the_next_call(config: FactoryConfig, commit: str) -> None:
    deploy(config, FakeExecutor({"make smoke": ContainerOutput(1, "no\n")}))
    executor = FakeExecutor()
    result = deploy(config, executor)
    assert result.passed and result.deploy == 2
    assert executor.scripts == [DIGEST_CMD, "make migrate", "make deploy", "make smoke"]
    assert read_deploy(deploy_record_path(config, RUN, 1)).status == "failed"


@pytest.mark.parametrize(
    "output",
    [
        ContainerOutput(1, "sha256:aaa\n"),
        ContainerOutput(0, "\n  \n"),
        ContainerOutput(None, "", True),
    ],
)
def test_no_digest_stops_before_any_step(
    config: FactoryConfig, commit: str, output: ContainerOutput
) -> None:
    executor = FakeExecutor({DIGEST_CMD: output})
    with pytest.raises(StagingError, match="digest_command gave no digest"):
        deploy(config, executor)
    assert executor.scripts == [DIGEST_CMD]
    assert not config.staging_dir(RUN).exists()


def test_no_staging_section_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, None)
    make_app(config)
    with pytest.raises(StagingError, match="no staging section"):
        deploy(config, FakeExecutor())


def test_no_app_clone_is_refused(config: FactoryConfig) -> None:
    with pytest.raises(StagingError, match="no app clone"):
        deploy(config, FakeExecutor())


# --- idempotency -----------------------------------------------------------------------


def test_same_digest_is_not_deployed_again(config: FactoryConfig, commit: str) -> None:
    first = deploy(config, FakeExecutor())
    executor = FakeExecutor()
    events = Events()
    again = deploy(config, executor, on_event=events)
    assert executor.scripts == [DIGEST_CMD]
    assert again.reused and again.passed
    assert again.deploy == first.deploy == 1
    assert again.digest == first.digest
    assert not deploy_record_path(config, RUN, 2).exists()
    assert events.kinds == [STAGING_SKIPPED_EVENT]


def test_same_given_digest_runs_nothing(config: FactoryConfig, commit: str) -> None:
    deploy(config, FakeExecutor(), image_digest="sha256:img")
    executor = FakeExecutor()
    again = deploy(config, executor, image_digest="sha256:img")
    assert executor.scripts == [] and again.reused


def test_a_new_digest_is_deployed(config: FactoryConfig, commit: str) -> None:
    deploy(config, FakeExecutor())
    newer = commit_to_app(config.app_dir(), {"build.digest": "sha256:bbb\n"})
    events = Events()
    result = deploy(config, FakeExecutor(), on_event=events)
    assert result.deploy == 2 and result.digest == "sha256:bbb" and result.commit == newer
    current = current_deploy(config, RUN)
    assert current is not None and current.digest == "sha256:bbb"
    assert events.kinds == [STAGING_DEPLOYED_EVENT]
    assert events.items[0][2]["record"] == f"runs/{RUN}/reports/staging/deploy-2.json"


def test_a_cut_off_deploy_reuses_its_number(config: FactoryConfig, commit: str) -> None:
    folder = config.staging_dir(RUN)
    folder.mkdir(parents=True)
    (folder / "deploy-1.log").write_text("cut off\n", encoding="utf-8")
    result = deploy(config, FakeExecutor())
    assert result.deploy == 1
    assert "cut off" not in result.log_path.read_text(encoding="utf-8")


def test_the_checkout_is_cleaned_before_a_deploy(config: FactoryConfig, commit: str) -> None:
    deploy(config, FakeExecutor())
    checkout = staging_checkout_dir(config, RUN)
    (checkout / "target").mkdir()
    (checkout / "target" / "old-build").write_text("x", encoding="utf-8")
    commit_to_app(config.app_dir(), {"build.digest": "sha256:ccc\n"})
    seen: list[bool] = []

    class Watching(FakeExecutor):
        def run(self, command: ContainerCommand) -> ContainerOutput:
            if command.script == "make migrate":
                seen.append((checkout / "target" / "old-build").exists())
            return super().run(command)

    deploy(config, Watching())
    assert seen == [False]


def test_a_checkout_of_another_repo_is_refused(config: FactoryConfig, commit: str) -> None:
    other = config.workspace_root / "other"
    other.mkdir(parents=True)
    git(other, "init", "-q")
    commit_to_app(other, {"x": "y"})
    checkout = staging_checkout_dir(config, RUN)
    checkout.parent.mkdir(parents=True)
    git(checkout.parent, "clone", "-q", str(other), str(checkout))
    with pytest.raises(StagingError, match="cannot check out"):
        deploy(config, FakeExecutor())


# --- config ----------------------------------------------------------------------------


def staging_with(**changes: Any) -> dict[str, Any]:
    return {**STAGING, **changes}


@pytest.mark.parametrize(
    ("staging", "message"),
    [
        (staging_with(steps=[]), "staging.steps"),
        (
            staging_with(steps=[{"name": "a", "command": "x"}, {"name": "a", "command": "y"}]),
            "duplicate step names",
        ),
        (staging_with(steps=[{"name": "digest", "command": "x"}]), "reserved"),
        (staging_with(steps=[{"name": "Bad Name", "command": "x"}]), "staging.steps"),
        (staging_with(env=["NOT-A-NAME"]), "not environment variable names"),
        (staging_with(env=["ANTHROPIC_API_KEY"]), "own credentials"),
        (staging_with(env=["database_url"]), "own credentials"),
        (staging_with(env=["GITHUB_TOKEN"]), "own credentials"),
        (staging_with(digest_command=""), "staging.digest_command"),
        (staging_with(timeout_seconds=0), "staging.timeout_seconds"),
    ],
)
def test_config_is_checked(tmp_path: Path, staging: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        make_config(tmp_path, staging)


def test_config_defaults(tmp_path: Path) -> None:
    minimal = {"digest_command": "git rev-parse HEAD", "steps": [{"name": "up", "command": "x"}]}
    staging = make_config(tmp_path, minimal).staging
    assert staging is not None
    assert staging.image == builder_image.IMAGE
    assert staging.network == "none"
    assert staging.timeout_seconds == 900
    assert staging.env == []


def test_example_config_staging_section_is_valid(tmp_path: Path) -> None:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    assert "staging" in data  # documented in the example ...
    config = make_config(tmp_path, data["staging"])  # ... and valid as written
    assert config.staging is not None
