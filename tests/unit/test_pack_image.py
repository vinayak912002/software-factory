"""Unit tests for decision 0092: a pack image, git excludes, a served staging app, and the
verifier's staging notes.

- ``builder.image`` picks the image of agent sessions and test runs;
- ``builder.git_exclude`` lines reach the app clone's ``.git/info/exclude``, so build
  output in a story worktree is never a changed file;
- ``staging.serve`` starts one detached service after the steps, checks it is ready, and
  restarts it on a reused deploy (Docker mocked with :class:`FakeServices`);
- ``verifier.staging_notes`` lands in the API contract, and the scenario run's ``/tmp``
  allows running a downloaded binary.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_staging_deploy import (
    ENV,
    FIXED,
    RUN,
    SMTP_VALUE,
    STAGING,
    TEMPLATE,
    Events,
    FakeExecutor,
    commit_to_app,
    git,
    make_app,
    make_config,
)

from factory.agents.container_executor import BuilderContainerExecutor
from factory.config import ConfigError, FactoryConfig, load_config
from factory.graph.worktree import (
    changes_since,
    create_worktree,
    ensure_app_clone,
    write_git_exclude,
)
from factory.release.staging import (
    READY_STEP,
    SERVE_STEP,
    STAGING_SERVICE_STARTED_EVENT,
    STAGING_SERVICE_STOPPED_EVENT,
    StagingError,
    current_deploy,
    deploy_to_staging,
    stop_staging_service,
)
from factory.release.verifier import (
    STAGING_NOTES_FILE,
    STAGING_NOTES_HEADER,
    ScenarioRun,
    scenario_docker_args,
    stage_api_contract,
)
from factory.rpi.test_runner import ContainerCommand, ContainerOutput
from factory.spec.index import build_spec_index

SMOKE = Path(__file__).resolve().parents[1] / "fixtures" / "smoke-pack"
SERVE: dict[str, Any] = {
    "name": "tldr-staging",
    "command": "python3 -m http.server 8000 --directory /workspace/target/release",
    "ready_command": "python3 -c 'probe'",
}
ENVIRON = {"SMTP_PASSWORD": SMTP_VALUE}


def served(serve: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return {**STAGING, "serve": dict(serve or SERVE), **extra}


class FakeServices:
    """Plays ``docker run -d``, ``inspect``, and ``rm -f`` for the staging service."""

    def __init__(self, start_exit: int = 0) -> None:
        self.started: list[tuple[str, ContainerCommand]] = []
        self.removed: list[str] = []
        self.live: set[str] = set()
        self.start_exit = start_exit
        self.calls: list[str] = []

    def start(self, command: ContainerCommand, name: str) -> ContainerOutput:
        self.calls.append(f"start {name}")
        self.started.append((name, command))
        if self.start_exit == 0:
            self.live.add(name)
        return ContainerOutput(self.start_exit, "container-id\n")

    def running(self, name: str) -> bool:
        return name in self.live

    def remove(self, name: str) -> None:
        self.calls.append(f"rm {name}")
        self.removed.append(name)
        self.live.discard(name)


def deploy(
    config: FactoryConfig,
    executor: FakeExecutor,
    services: FakeServices,
    events: Events | None = None,
) -> Any:
    return deploy_to_staging(
        config,
        run_id=RUN,
        executor=executor,
        environ=ENVIRON,
        on_event=events,
        now=lambda: FIXED,
        sleep=lambda _s: None,
        services=services,
    )


# --- config --------------------------------------------------------------------------


def test_builder_defaults_to_the_python_image(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    assert config.builder.image == "factory-builder"
    assert config.builder.git_exclude == []


@pytest.mark.parametrize("line", ["", "  ", "# note", "!keep", "a\nb"])
def test_git_exclude_refuses_non_patterns(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError, match="git_exclude"):
        make_config_with(tmp_path, builder={"git_exclude": [line]})


def test_serve_needs_a_network(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"staging\.serve needs"):
        make_config(tmp_path, served(network="none"))


@pytest.mark.parametrize("name", [SERVE_STEP, READY_STEP])
def test_serve_and_ready_are_reserved_step_names(tmp_path: Path, name: str) -> None:
    steps = [*STAGING["steps"], {"name": name, "command": "x"}]
    with pytest.raises(ConfigError, match=r"reserved for staging\.serve"):
        make_config(tmp_path, {**STAGING, "steps": steps})


def make_config_with(tmp_path: Path, **sections: Any) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    data.update(sections)
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


# --- builder.image -------------------------------------------------------------------


def test_session_executor_uses_builder_image(tmp_path: Path) -> None:
    config = make_config_with(tmp_path, builder={"image": "factory-builder-rust"})
    executor = BuilderContainerExecutor(
        config,
        run_id=RUN,
        story_key="S-1",
        worktree=tmp_path,
        pack_snapshot=tmp_path,
        policy_for=lambda _request: None,  # type: ignore[arg-type,return-value]
    )
    assert executor.image == "factory-builder-rust"
    explicit = BuilderContainerExecutor(
        config,
        run_id=RUN,
        story_key="S-1",
        worktree=tmp_path,
        pack_snapshot=tmp_path,
        policy_for=lambda _request: None,  # type: ignore[arg-type,return-value]
        image="other",
    )
    assert explicit.image == "other"


def test_test_runs_use_builder_image(tmp_path: Path) -> None:
    from test_test_runner import make_task

    from factory.rpi.test_runner import run_task_tests

    config = make_config_with(
        tmp_path,
        builder={"image": "factory-builder-rust"},
        test_runner={
            "test_command": "cargo test {name}",
            "checks": {"lint": "l", "typecheck": "t", "build": "b"},
        },
    )
    seen: list[str] = []

    class Exec:
        def run(self, command: ContainerCommand) -> ContainerOutput:
            seen.append(command.image)
            return ContainerOutput(0, "ok\n")

    worktree = tmp_path / "wt"
    worktree.mkdir()
    pack = tmp_path / "packsnap"
    pack.mkdir()
    run_task_tests(
        make_task(),
        config,
        run_id=RUN,
        worktree=worktree,
        pack_snapshot=pack,
        label="attempt-1",
        executor=Exec(),
    )
    assert seen and set(seen) == {"factory-builder-rust"}


# --- builder.git_exclude -------------------------------------------------------------


def test_write_git_exclude_appends_once(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    exclude = repo / ".git" / "info" / "exclude"
    before = exclude.read_bytes() if exclude.exists() else b""
    assert write_git_exclude(repo, ["target/", "*.profraw"]) is True
    assert write_git_exclude(repo, ["target/"]) is False
    assert write_git_exclude(repo, []) is False
    text = exclude.read_bytes()
    assert text.startswith(before)
    assert text.count(b"target/\n") == 1 and b"*.profraw\n" in text
    assert b"\r" not in text


def test_story_worktree_ignores_build_output(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q", "-b", "main")
    commit_to_app(source, {"README.md": "app\n"})
    config = make_config_with(
        tmp_path,
        app_repo=str(source),
        app_default_branch="main",
        builder={"git_exclude": ["target/"]},
    )
    app = ensure_app_clone(config)
    worktree = create_worktree(RUN, "S-1", config, summary="story")
    base = git(worktree, "rev-parse", "HEAD")
    (worktree / "target" / "debug").mkdir(parents=True)
    (worktree / "target" / "debug" / "tldr").write_bytes(b"\x7fELF")
    (worktree / "src.rs").write_bytes(b"fn main() {}\n")
    assert changes_since(worktree, base) == ["src.rs"]
    # A repeat finds the lines already there.
    assert write_git_exclude(app, ["target/"]) is False


# --- staging.serve -------------------------------------------------------------------


def test_serve_starts_after_the_steps_and_is_recorded(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    executor, services, events = FakeExecutor(), FakeServices(), Events()
    result = deploy(config, executor, services, events)

    assert result.passed
    names = [s.name for s in result.steps]
    assert names == ["migrate", "deploy", "smoke", SERVE_STEP, READY_STEP]
    assert all(s.result == "pass" for s in result.steps)
    # Removed before the checkout is cleaned, then started once.
    assert services.calls == ["rm tldr-staging", "rm tldr-staging", "start tldr-staging"]
    name, command = services.started[0]
    assert name == "tldr-staging"
    assert command.script == SERVE["command"]
    assert command.image == STAGING["image"]
    assert command.network == "staging-net"
    assert [(m.target, m.read_only) for m in command.mounts] == [("/workspace", True)]
    assert command.env_names == ("SMTP_PASSWORD",)
    assert executor.scripts[-1] == SERVE["ready_command"]
    assert STAGING_SERVICE_STARTED_EVENT in events.kinds
    saved = json.loads(result.record_path.read_text(encoding="utf-8"))
    assert [s["name"] for s in saved["steps"]][-2:] == [SERVE_STEP, READY_STEP]


def test_serve_image_overrides_staging_image(tmp_path: Path) -> None:
    config = make_config(tmp_path, served({**SERVE, "image": "static-server"}))
    make_app(config)
    services = FakeServices()
    deploy(config, FakeExecutor(), services)
    assert services.started[0][1].image == "static-server"


def test_failed_step_skips_the_service(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services = FakeServices()
    executor = FakeExecutor({"make deploy": ContainerOutput(1, "boom\n")})
    result = deploy(config, executor, services)
    assert result.status == "failed"
    assert [s.result for s in result.steps][-2:] == ["skipped", "skipped"]
    assert services.started == []


def test_service_never_ready_fails_the_deploy(tmp_path: Path) -> None:
    config = make_config(tmp_path, served(health_retries=2))
    make_app(config)
    services = FakeServices()
    executor = FakeExecutor({SERVE["ready_command"]: ContainerOutput(7, "refused\n")})
    result = deploy(config, executor, services)
    assert result.status == "failed" and result.failed_step == READY_STEP
    assert executor.scripts.count(SERVE["ready_command"]) == 3
    assert not services.running("tldr-staging")
    assert current_deploy(config, RUN) is None


def test_service_that_does_not_start_fails_the_deploy(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services = FakeServices(start_exit=125)
    executor = FakeExecutor()
    result = deploy(config, executor, services)
    assert result.failed_step == SERVE_STEP
    assert result.steps[-1].result == "skipped"
    assert SERVE["ready_command"] not in executor.scripts


def test_reused_deploy_restarts_a_stopped_service(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services = FakeServices()
    first = deploy(config, FakeExecutor(), services)
    # Still running: nothing restarts.
    again = deploy(config, FakeExecutor(), services)
    assert again.reused and len(services.started) == 1
    # The engine restarted: the reused deploy starts it again.
    services.live.clear()
    events = Events()
    third = deploy(config, FakeExecutor(), services, events)
    assert third.reused and third.deploy == first.deploy
    assert len(services.started) == 2
    assert STAGING_SERVICE_STARTED_EVENT in events.kinds


def test_reused_deploy_whose_service_will_not_start_raises(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services = FakeServices()
    deploy(config, FakeExecutor(), services)
    services.live.clear()
    services.start_exit = 125
    with pytest.raises(StagingError, match="did not start again"):
        deploy(config, FakeExecutor(), services)


def test_new_digest_replaces_the_service(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services = FakeServices()
    deploy(config, FakeExecutor(), services)
    commit_to_app(config.app_dir(), {"build.digest": "sha256:bbb\n"})
    second = deploy(config, FakeExecutor(), services)
    assert second.deploy == 2 and not second.reused
    assert len(services.started) == 2
    assert services.running("tldr-staging")


def test_stop_staging_service(tmp_path: Path) -> None:
    config = make_config(tmp_path, served())
    make_app(config)
    services, events = FakeServices(), Events()
    deploy(config, FakeExecutor(), services)
    assert stop_staging_service(config, services=services, on_event=events) is True
    assert events.kinds == [STAGING_SERVICE_STOPPED_EVENT]
    assert stop_staging_service(config, services=services) is False
    (tmp_path / "plain").mkdir()
    plain = make_config(tmp_path / "plain")
    assert stop_staging_service(plain, services=services) is False


def test_docker_services_start_is_detached_and_hardened() -> None:
    from factory.release.staging import DockerServices
    from factory.rpi.test_runner import Mount, docker_run_args

    command = ContainerCommand(
        image="factory-builder-rust",
        mounts=(Mount(Path.cwd(), "/workspace", read_only=True),),
        script="serve",
        network="staging-net",
        timeout_seconds=60,
    )
    captured: list[list[str]] = []

    def fake(args: list[str], *, timeout: float) -> ContainerOutput:
        captured.append(args)
        return ContainerOutput(0, "id\n")

    services = DockerServices()
    services._docker = fake  # type: ignore[method-assign]
    services.start(command, "tldr-staging")
    expected = docker_run_args(command, "tldr-staging")
    expected.insert(2, "-d")
    assert captured[0] == expected
    assert "--read-only" in expected and "--rm" in expected


# --- verifier ------------------------------------------------------------------------


def test_staging_notes_join_the_api_contract(tmp_path: Path) -> None:
    notes = "STAGING_URL/tldr is the Linux x86_64 binary; download it and run it."
    config = make_config_with(tmp_path, verifier={"staging_notes": notes})
    snapshot = tmp_path / "snapshot"
    shutil.copytree(SMOKE / "build-input", snapshot / "build-input")
    index = build_spec_index(snapshot)
    target = stage_api_contract(config, RUN, snapshot, index)
    text = (target / STAGING_NOTES_FILE).read_bytes().decode("utf-8")
    assert text == STAGING_NOTES_HEADER + notes + "\n"
    none = make_config_with(tmp_path / "none")
    assert not (stage_api_contract(none, RUN, snapshot, index) / STAGING_NOTES_FILE).exists()


def test_scenario_run_tmp_allows_exec(tmp_path: Path) -> None:
    run = ScenarioRun(
        tests_dir=tmp_path,
        runner_dir=tmp_path,
        results_dir=tmp_path,
        image="factory-verifier",
        network="staging-net",
        staging_url="http://tldr-staging:8000",
        timeout_seconds=60,
    )
    args = scenario_docker_args(run, "scenario-1")
    tmpfs = [args[i + 1] for i, a in enumerate(args) if a == "--tmpfs"]
    assert tmpfs[0] == "/tmp:rw,exec,nosuid"
    assert tmpfs[1].startswith("/home/verifier:rw,exec,nosuid,")
    assert "STAGING_URL" in args and "http://tldr-staging:8000" not in args


# --- test_runner.format_tests (decision 0094) ----------------------------------------

RUNNER = {
    "test_command": "cargo test {name}",
    "checks": {"lint": "l", "typecheck": "t", "build": "b"},
}


class RecordingExecutor:
    def __init__(self, out: ContainerOutput) -> None:
        self.out = out
        self.commands: list[ContainerCommand] = []

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        return self.out


def test_format_tests_needs_the_files_placeholder(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="format_tests must contain"):
        make_config_with(tmp_path, test_runner={**RUNNER, "format_tests": "rustfmt"})


def test_format_tests_runs_once_on_the_quoted_files(tmp_path: Path) -> None:
    from factory.agents.test_writer import TESTS_FORMATTED_EVENT, format_tests

    config = make_config_with(
        tmp_path,
        builder={"image": "factory-builder-rust"},
        test_runner={**RUNNER, "format_tests": "rustfmt --edition 2021 {files}"},
    )
    worktree = tmp_path / "wt"
    (worktree / "tests").mkdir(parents=True)
    (worktree / "tests" / "a b.rs").write_bytes(b"fn x(){}\n")
    (worktree / "tests" / "c.rs").write_bytes(b"fn y(){}\n")
    executor, events = RecordingExecutor(ContainerOutput(0, "")), Events()
    files = ["tests/a b.rs", "tests/c.rs", "tests/gone.rs"]
    assert format_tests(config, worktree, files, executor=executor, emit=events) == []
    [command] = executor.commands
    assert command.script == "rustfmt --edition 2021 'tests/a b.rs' tests/c.rs"
    assert command.image == "factory-builder-rust" and command.network == "none"
    assert [(m.target, m.read_only) for m in command.mounts] == [("/workspace", False)]
    assert events.kinds == [TESTS_FORMATTED_EVENT]


def test_format_failure_is_a_problem(tmp_path: Path) -> None:
    from factory.agents.test_writer import format_tests

    config = make_config_with(tmp_path, test_runner={**RUNNER, "format_tests": "rustfmt {files}"})
    worktree = tmp_path / "wt"
    (worktree / "tests").mkdir(parents=True)
    (worktree / "tests" / "a.rs").write_bytes(b"fn x(\n")
    executor = RecordingExecutor(ContainerOutput(1, "error: expected one of\n"))
    problems = format_tests(config, worktree, ["tests/a.rs"], executor=executor)
    assert problems == ["format_tests failed (exit 1): error: expected one of"]


def test_format_tests_unset_runs_nothing(tmp_path: Path) -> None:
    from factory.agents.test_writer import format_tests

    config = make_config_with(tmp_path, test_runner=RUNNER)
    executor = RecordingExecutor(ContainerOutput(0, ""))
    assert format_tests(config, tmp_path, ["tests/a.rs"], executor=executor) == []
    assert executor.commands == []


# --- deviation IDs (decision 0095) ---------------------------------------------------


def test_deviation_rows_are_spec_ids_but_not_acs(tmp_path: Path) -> None:
    snapshot = tmp_path / "snapshot"
    shutil.copytree(SMOKE / "build-input", snapshot / "build-input")
    extra = snapshot / "build-input" / "09-deviations.md"
    extra.write_bytes(
        b"# 09 - Deviations\n\n## Allowed deviations\n\n"
        b"| ID | Python behaviour | Rust behaviour |\n|---|---|---|\n"
        b"| D-07 | Prints shell completion. | Prints a not-supported notice. |\n"
    )
    index = build_spec_index(snapshot)
    assert "D-07" in index.all_ids()
    assert "not-supported notice" in index.get_by_id("D-07").text
    acs = [i for i in index.all_ids() if i.startswith("AC-")]
    assert acs == ["AC-001", "AC-002", "AC-003", "AC-004"]


# --- the shared formatter helper (decision 0100) -------------------------------------


class RustfmtLike:
    """Plays a formatter that, like rustfmt on lib.rs, also rewrites a declared module."""

    def __init__(self, worktree: Path, also: str, exit_code: int = 0) -> None:
        self.worktree, self.also, self.exit_code = worktree, also, exit_code
        self.scripts: list[str] = []

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.scripts.append(command.script)
        for rel in ("src/lib.rs", self.also):
            path = self.worktree / rel
            path.write_bytes(path.read_bytes() + b"// formatted\n")
        return ContainerOutput(self.exit_code, "error: bad\n" if self.exit_code else "")


def fmt_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "wt"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q")
    for rel in ("src/lib.rs", "src/platform.rs", "src/cli.rs", "README.md"):
        (repo / rel).write_bytes(b"x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    return repo


def test_format_files_restores_files_it_was_not_given(tmp_path: Path) -> None:
    from factory.checks.formatting import format_files

    config = make_config_with(tmp_path / "cfg", test_runner={**RUNNER, "format_globs": ["*.rs"]})
    repo = fmt_repo(tmp_path)
    (repo / "src/lib.rs").write_bytes(b"pub mod platform;\n")  # the session's change
    fmt = RustfmtLike(repo, also="src/platform.rs")
    done = format_files(config, repo, ["src/lib.rs", "README.md"], "rustfmt {files}", executor=fmt)
    assert fmt.scripts == ["rustfmt src/lib.rs"]  # README.md does not match *.rs
    assert done.ran and done.files == ("src/lib.rs",) and done.restored == ("src/platform.rs",)
    # Back to HEAD as git sees it (checkout may write CRLF where core.autocrlf is set).
    assert git(repo, "status", "--porcelain", "--", "src/platform.rs") == ""
    assert (repo / "src/lib.rs").read_bytes().endswith(b"// formatted\n")


def test_format_files_never_restores_a_file_the_session_changed(tmp_path: Path) -> None:
    from factory.checks.formatting import format_files

    config = make_config_with(tmp_path / "cfg", test_runner={**RUNNER, "format_globs": ["*.rs"]})
    repo = fmt_repo(tmp_path)
    (repo / "src/cli.rs").write_bytes(b"agent edit\n")  # changed by the session, not a target
    done = format_files(
        config, repo, ["src/lib.rs"], "rustfmt {files}", executor=RustfmtLike(repo, "src/cli.rs")
    )
    assert done.restored == ()
    assert (repo / "src/cli.rs").read_bytes() == b"agent edit\n// formatted\n"


def test_format_files_reports_a_failure_and_skips_when_unset(tmp_path: Path) -> None:
    from factory.checks.formatting import format_files

    config = make_config_with(tmp_path / "cfg", test_runner=RUNNER)
    repo = fmt_repo(tmp_path)
    fmt = RustfmtLike(repo, also="src/platform.rs", exit_code=1)
    done = format_files(config, repo, ["src/lib.rs"], "rustfmt {files}", executor=fmt)
    assert done.problems == ("formatter failed (exit 1): error: bad",)
    assert done.restored == ("src/platform.rs",)
    idle = RustfmtLike(repo, also="src/platform.rs")
    assert format_files(config, repo, ["src/lib.rs"], None, executor=idle).ran is False
    assert idle.scripts == []


def test_format_code_needs_the_files_placeholder(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="format_code must contain"):
        make_config_with(tmp_path, test_runner={**RUNNER, "format_code": "cargo fmt"})


# --- formatting the story's tests before the lock (decision 0127) --------------------


class Reformatter:
    """Plays rustfmt: appends a line to each file named in the script."""

    def __init__(self, worktree: Path) -> None:
        self.worktree = worktree
        self.scripts: list[str] = []

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.scripts.append(command.script)
        for rel in command.script.split()[3:]:
            path = self.worktree / rel
            path.write_bytes(path.read_bytes() + b"// formatted\n")
        return ContainerOutput(0, "")


def story_repo(tmp_path: Path) -> Path:
    """``main`` with one old test, then a story branch with two new ones."""
    repo = tmp_path / "wt"
    (repo / "tests").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "tests" / "old.rs").write_bytes(b"fn old(){}\n")
    (repo / "README.md").write_bytes(b"x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "story/S-1")
    (repo / "tests" / "a.rs").write_bytes(b"fn a(){}\n")
    (repo / "tests" / "b.rs").write_bytes(b"fn b(){}\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "S-1: tests from test writer session 2")
    return repo


def test_before_the_lock_every_story_test_is_formatted_and_committed(tmp_path: Path) -> None:
    from factory.agents.test_writer import TESTS_FORMATTED_BEFORE_LOCK_EVENT, format_before_lock

    config = make_config_with(
        tmp_path, test_runner={**RUNNER, "format_tests": "rustfmt --edition 2021 {files}"}
    )
    repo = story_repo(tmp_path)
    executor, events = Reformatter(repo), Events()
    commit = format_before_lock(config, repo, "S-1", executor=executor, emit=events)
    assert commit is not None
    # Only the story's own test files, not main's or non-test files.
    assert executor.scripts == ["rustfmt --edition 2021 tests/a.rs tests/b.rs"]
    subject = git(repo, "log", "-1", "--format=%s").strip()
    assert subject == "S-1: format tests before the lock"
    assert git(repo, "status", "--porcelain").strip() == ""
    assert events.kinds == [TESTS_FORMATTED_BEFORE_LOCK_EVENT]


def test_already_formatted_tests_make_no_commit(tmp_path: Path) -> None:
    from factory.agents.test_writer import format_before_lock

    config = make_config_with(tmp_path, test_runner={**RUNNER, "format_tests": "rustfmt {files}"})
    repo = story_repo(tmp_path)
    head = git(repo, "rev-parse", "HEAD").strip()
    executor = RecordingExecutor(ContainerOutput(0, ""))  # changes nothing
    assert format_before_lock(config, repo, "S-1", executor=executor) is None
    assert git(repo, "rev-parse", "HEAD").strip() == head


# --- the merge gate's suite run (decision 0129) --------------------------------------


def test_the_suite_runs_once_and_is_judged_by_its_exit(tmp_path: Path) -> None:
    from factory.rpi.test_runner import SUITE_ID, run_suite_tests

    config = make_config_with(
        tmp_path,
        builder={"image": "factory-builder-rust"},
        test_runner={**RUNNER, "suite_command": "cargo test --all-targets"},
    )
    worktree, pack = tmp_path / "wt", tmp_path / "pack"
    worktree.mkdir()
    pack.mkdir()
    ok = RecordingExecutor(ContainerOutput(0, "test result: ok. 3 passed\n"))
    run = run_suite_tests(
        config, run_id=RUN, story_key="S-1", worktree=worktree, pack_snapshot=pack,
        label="merge-abc", executor=ok,
    )
    assert run is not None and run["passed"] and run["tests"] == [{"id": SUITE_ID, "result": "pass"}]
    [command] = ok.commands
    assert command.script == "cargo test --all-targets" and command.network == "none"
    assert (config.workspace_root / run["log"]).is_file()

    bad = RecordingExecutor(ContainerOutput(101, "test ac_048 ... FAILED\n"))
    failed = run_suite_tests(
        config, run_id=RUN, story_key="S-1", worktree=worktree, pack_snapshot=pack,
        label="merge-abc", executor=bad,
    )
    assert failed is not None and not failed["passed"]
    assert failed["failures"][0]["name"] == SUITE_ID


def test_no_suite_command_means_no_suite_run(tmp_path: Path) -> None:
    from factory.rpi.test_runner import run_suite_tests

    config = make_config_with(tmp_path, test_runner=RUNNER)
    executor = RecordingExecutor(ContainerOutput(0, ""))
    assert run_suite_tests(
        config, run_id=RUN, story_key="S-1", worktree=tmp_path, pack_snapshot=tmp_path,
        label="merge-abc", executor=executor,
    ) is None
    assert executor.commands == []


def test_a_failed_suite_run_blocks_the_merge_gate() -> None:
    from factory.release.pr import _test_problems

    passing = {"log": "a.log", "tests": [{"id": "@AC-001", "result": "pass"}], "checks": {"lint": "pass"}}
    suite = {"log": "s.log", "tests": [{"id": "suite", "result": "fail"}], "checks": {}}
    assert _test_problems([passing]) == []
    assert _test_problems([passing, suite]) == ["tests: suite fail (s.log)"]
