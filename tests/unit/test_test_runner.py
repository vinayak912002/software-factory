"""Unit tests for factory.rpi.test_runner (brief §7.13, §7.15; decision 0033).

Container calls are mocked with :class:`FakeExecutor`, which records every
:class:`ContainerCommand` and answers from a script. The real image is exercised by the
opt-in ``tests/integration/test_builder_container.py``.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from factory.agents import builder_image
from factory.checks.fingerprints import error_fingerprint
from factory.config import ConfigError, FactoryConfig, load_config
from factory.jira.plan_loader import Task, TestId
from factory.rpi.test_runner import (
    CHECKS,
    ContainerCommand,
    ContainerOutput,
    Mount,
    TestRunError,
    docker_run_args,
    filter_name,
    log_path,
    render_test_command,
    run_task_tests,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
RUNNER: dict[str, Any] = {
    "test_command": "cargo test -- {name}",
    "checks": {
        "lint": "cargo clippy -- -D warnings",
        "typecheck": "cargo check",
        "build": "cargo build",
    },
    "timeout_seconds": 300,
}


def make_config(
    tmp_path: Path, test_runner: dict[str, Any] | None = RUNNER, **extra: Any
) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    if test_runner is None:
        data.pop("test_runner", None)  # the template has one; None means no section
    else:
        data["test_runner"] = test_runner
    data.update(extra)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


def make_task(*test_ids: TestId) -> Task:
    return Task(
        key="PROJ-3",
        id="10003",
        summary="Cache pages",
        story_key="PROJ-2",
        layer="domain",
        risk="low",
        files=("src/cache.rs",),
        ac_ids=("AC-007",),
        br_ids=(),
        test_ids=test_ids,
        depends_on=(),
        checklist=(),
    )


TASK = make_task(TestId("AC-007", "unit"), TestId("AC-033", "unit"), TestId("AC-007"))


class FakeExecutor:
    """Records commands; ``answer(script)`` gives the output (default: exit 0, 'ok')."""

    def __init__(self, answer: Callable[[str], ContainerOutput] | None = None) -> None:
        self.commands: list[ContainerCommand] = []
        self.answer = answer or (lambda _script: ContainerOutput(0, "ok\n"))

    def run(self, command: ContainerCommand) -> ContainerOutput:
        self.commands.append(command)
        return self.answer(command.script)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return make_config(tmp_path)


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    worktree = config.worktrees_dir(RUN) / "PROJ-2"
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    worktree.mkdir(parents=True)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


def run(
    config: FactoryConfig,
    dirs: tuple[Path, Path],
    executor: FakeExecutor,
    task: Task = TASK,
    label: str = "baseline",
    **kwargs: Any,
) -> Any:
    worktree, snapshot = dirs
    return run_task_tests(
        task,
        config,
        run_id=RUN,
        worktree=worktree,
        pack_snapshot=snapshot,
        label=label,
        executor=executor,
        **kwargs,
    )


# --- names and commands ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("test_id", "name"),
    [
        (TestId("AC-007", "unit"), "ac_007__unit__"),
        (TestId("AC-007"), "ac_007__"),
        (TestId("AC-12", "happy-path"), "ac_12__happy_path__"),
    ],
)
def test_filter_name(test_id: TestId, name: str) -> None:
    assert filter_name(test_id) == name


def test_filter_names_do_not_match_other_ids() -> None:
    tests = ["ac_70__unit__x", "ac_7__unit_io__y", "ac_7__unit__z"]
    picked = [t for t in tests if filter_name(TestId("AC-7", "unit")) in t]
    assert picked == ["ac_7__unit__z"]
    assert [t for t in tests if filter_name(TestId("AC-7")) in t] == tests[1:]


def test_render_test_command_quotes_values() -> None:
    template = "run {name} --tag {tag}"
    assert render_test_command(template, TestId("AC-007", "unit")) == (
        "run ac_007__unit__ --tag @AC-007:unit"
    )
    # Braces elsewhere in the command are left alone (no str.format).
    assert render_test_command("awk '{print}' {name}", TestId("AC-1")) == "awk '{print}' ac_1__"


# --- selection and mounts --------------------------------------------------------------


def test_runs_the_checks_then_only_the_tasks_test_ids(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    executor = FakeExecutor()
    result = run(config, dirs, executor)
    assert [c.script for c in executor.commands] == [
        "cargo clippy -- -D warnings",
        "cargo check",
        "cargo build",
        "cargo test -- ac_007__unit__",
        "cargo test -- ac_033__unit__",
        "cargo test -- ac_007__",
    ]
    assert list(result.checks) == list(CHECKS)
    assert list(result.tests) == ["@AC-007:unit", "@AC-033:unit", "@AC-007"]


def test_duplicate_test_ids_run_once(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    executor = FakeExecutor()
    task = make_task(TestId("AC-001"), TestId("AC-001"))
    result = run(config, dirs, executor, task=task)
    assert len(executor.commands) == len(CHECKS) + 1
    assert list(result.tests) == ["@AC-001"]


def test_task_without_test_ids_runs_only_checks(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    executor = FakeExecutor()
    result = run(config, dirs, executor, task=make_task())
    assert len(executor.commands) == len(CHECKS)
    assert result.tests == {} and result.passed


def test_container_gets_the_worktree_and_read_only_pack_only(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    executor = FakeExecutor()
    run(config, dirs, executor)
    worktree, snapshot = dirs
    for command in executor.commands:
        assert command.image == "factory-builder"
        assert command.workdir == "/workspace"
        assert command.network == "none"
        assert command.timeout_seconds == 300
        assert command.mounts == (
            Mount(worktree, "/workspace", read_only=False),
            Mount(snapshot, "/pack", read_only=True),
        )
        assert all(isinstance(m.source, Path) for m in command.mounts)


def test_docker_run_args(tmp_path: Path) -> None:
    command = ContainerCommand(
        image="factory-builder",
        mounts=(Mount(tmp_path / "wt", "/workspace", False), Mount(tmp_path / "p", "/pack", True)),
        script="cargo test -- ac_1__",
        network="none",
        timeout_seconds=10,
    )
    args = docker_run_args(command, "factory-test-x")
    assert args[:5] == ["docker", "run", "--rm", "--name", "factory-test-x"]
    joined = " ".join(args)
    for part in [
        "--read-only",
        "--tmpfs /tmp:rw,exec,nosuid",
        "--tmpfs /home/builder:rw,exec,nosuid,uid=10001,gid=10001,mode=0700",
        "--network none",
        "--user builder",
        "--workdir /workspace",
        "--env PATH=/opt/app-tools/bin:/usr/local/bin:/usr/bin:/bin",
    ]:
        assert part in joined
    mounts = [args[i + 1] for i, a in enumerate(args) if a == "--mount"]
    assert mounts == [
        f"type=bind,source={(tmp_path / 'wt').resolve()},target=/workspace",
        f"type=bind,source={(tmp_path / 'p').resolve()},target=/pack,readonly",
    ]
    assert args[-4:] == ["factory-builder", "sh", "-c", "cargo test -- ac_1__"]
    assert "-v" not in args and "--privileged" not in args
    assert not any("docker.sock" in a for a in args)
    # No secret reaches a test container: the one variable is the fixed, non-secret
    # PATH to the app's test tools (decision 0076).
    assert "-e" not in args and "--env-file" not in args
    envs = [args[i + 1] for i, a in enumerate(args) if a == "--env"]
    assert envs == [f"PATH={builder_image.TEST_RUN_PATH}"]


def test_paths_with_a_comma_cannot_be_mounted(tmp_path: Path) -> None:
    command = ContainerCommand(
        image="i",
        mounts=(Mount(tmp_path / "a,b", "/workspace", False),),
        script="x",
        network="none",
        timeout_seconds=1,
    )
    with pytest.raises(TestRunError, match="--mount"):
        docker_run_args(command, "n")


# --- results ---------------------------------------------------------------------------


def failing(
    pattern: str, output: str = "error[E0425]: cannot find value\n"
) -> Callable[[str], ContainerOutput]:
    return lambda script: (
        ContainerOutput(101, output) if re.search(pattern, script) else ContainerOutput(0, "ok\n")
    )


def test_pass_and_fail_per_test_and_check(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    result = run(config, dirs, FakeExecutor(failing(r"clippy|ac_033")))
    assert result.checks == {"lint": "fail", "typecheck": "pass", "build": "pass"}
    assert result.tests == {"@AC-007:unit": "pass", "@AC-033:unit": "fail", "@AC-007": "pass"}
    assert not result.passed
    assert [(f.kind, f.name) for f in result.failures] == [
        ("check", "lint"),
        ("test", "@AC-033:unit"),
    ]


def test_all_passing(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    result = run(config, dirs, FakeExecutor())
    assert result.passed and result.failures == ()
    assert set(result.tests.values()) == {"pass"} and set(result.checks.values()) == {"pass"}
    assert result.failure_summary() == "All tests and checks passed."


def test_baseline_before_the_build_fails_everything(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    result = run(config, dirs, FakeExecutor(lambda _s: ContainerOutput(1, "no src\n")))
    assert set(result.tests.values()) == {"fail"} and set(result.checks.values()) == {"fail"}
    assert len(result.failures) == len(CHECKS) + 3


def test_filter_matching_no_test_fails_with_tests_ran_regex(tmp_path: Path) -> None:
    config = make_config(tmp_path, {**RUNNER, "tests_ran_regex": r"test result: ok\. [1-9]"})
    worktree = config.worktrees_dir(RUN) / "PROJ-2"
    snapshot = config.workspace_root / "pack" / "s"
    worktree.mkdir(parents=True)
    snapshot.mkdir(parents=True)

    def answer(script: str) -> ContainerOutput:
        if "ac_007__unit__" in script:
            return ContainerOutput(0, "test result: ok. 2 passed; 0 failed\n")
        if script.startswith("cargo test"):
            return ContainerOutput(0, "running 0 tests\ntest result: ok. 0 passed; 0 failed\n")
        return ContainerOutput(0, "fine\n")  # checks are not judged by the regex

    result = run(config, (worktree, snapshot), FakeExecutor(answer))
    assert result.checks == {"lint": "pass", "typecheck": "pass", "build": "pass"}
    assert result.tests == {"@AC-007:unit": "pass", "@AC-033:unit": "fail", "@AC-007": "fail"}
    assert "no test ran" in result.failures[0].excerpt


def test_without_tests_ran_regex_exit_zero_passes(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    result = run(config, dirs, FakeExecutor(lambda _s: ContainerOutput(0, "running 0 tests\n")))
    assert result.passed


def test_timeout_is_a_failure(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    def answer(script: str) -> ContainerOutput:
        if script == "cargo build":
            return ContainerOutput(None, "Compiling...\n", timed_out=True)
        return ContainerOutput(0, "ok\n")

    result = run(config, dirs, FakeExecutor(answer))
    assert result.checks["build"] == "fail"
    assert result.failures[0].excerpt.startswith("timed out after 300s")
    assert "timed out" in result.log_path.read_text(encoding="utf-8")


def test_failures_are_fingerprinted_with_the_given_fingerprinter(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    seen: list[str] = []

    def fingerprinter(text: str) -> str:
        seen.append(text)
        return "fp-" + str(len(seen))

    output = "".join(f"line {i}\n" for i in range(100))
    result = run(
        config, dirs, FakeExecutor(failing("cargo build", output)), fingerprinter=fingerprinter
    )
    (failure,) = result.failures
    assert failure.fingerprint == "fp-1"
    assert seen == [failure.excerpt]
    lines = failure.excerpt.splitlines()
    assert lines[0] == "line 60" and lines[-1] == "line 99"  # last 40 lines only
    assert "check build failed (fingerprint fp-1)" in result.failure_summary()
    assert "line 99" in result.failure_summary()


def test_default_fingerprint_is_the_normalized_one(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    """The default ignores the path and line; a different message is a different failure."""
    first = run(config, dirs, FakeExecutor(failing("ac_033", "panicked at src/cache.rs:12\n")))
    moved = run(config, dirs, FakeExecutor(failing("ac_033", "panicked at src/lru.rs:40\n")))
    other = run(config, dirs, FakeExecutor(failing("ac_033", "overflowed at src/cache.rs:12\n")))
    (failure,) = first.failures
    assert failure.fingerprint == error_fingerprint(failure.excerpt)
    assert moved.failures[0].fingerprint == failure.fingerprint
    assert other.failures[0].fingerprint != failure.fingerprint


def test_same_failure_gives_the_same_fingerprint(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    executor = FakeExecutor(failing("ac_033"))
    first = run(config, dirs, executor, label="attempt-1").failures[0].fingerprint
    second = run(config, dirs, executor, label="attempt-2").failures[0].fingerprint
    assert first == second


# --- log -------------------------------------------------------------------------------


def test_log_is_written_under_logs_dir(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    result = run(config, dirs, FakeExecutor(failing("ac_033", "panicked at src/cache.rs:12\n")))
    expected = config.runs_dir(RUN) / "logs" / "PROJ-2" / "PROJ-3.baseline.log"
    assert result.log_path == expected == log_path(config, RUN, TASK, "baseline")
    assert result.log_relpath == "runs/run-1/logs/PROJ-2/PROJ-3.baseline.log"
    text = expected.read_text(encoding="utf-8")
    assert "=== check lint: cargo clippy -- -D warnings" in text
    assert "=== test @AC-033:unit: cargo test -- ac_033__unit__" in text
    assert "panicked at src/cache.rs:12" in text
    assert "=== test @AC-033:unit: fail (exit 101," in text
    assert "=== test @AC-007:unit: pass (exit 0," in text
    assert not list(expected.parent.glob("*.tmp"))


def test_rerun_with_the_same_label_rewrites_the_log(
    config: FactoryConfig, dirs: tuple[Path, Path]
) -> None:
    first = run(config, dirs, FakeExecutor(failing("ac_033", "FIRST RUN\n")))
    second = run(config, dirs, FakeExecutor(failing("ac_033", "SECOND RUN\n")))
    assert first.log_path == second.log_path
    text = second.log_path.read_text(encoding="utf-8")
    assert "SECOND RUN" in text and "FIRST RUN" not in text
    assert len(list(second.log_path.parent.iterdir())) == 1


def test_other_labels_keep_their_own_logs(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    run(config, dirs, FakeExecutor(), label="baseline")
    run(config, dirs, FakeExecutor(), label="attempt-1")
    names = sorted(p.name for p in config.logs_dir(RUN).joinpath("PROJ-2").iterdir())
    assert names == ["PROJ-3.attempt-1.log", "PROJ-3.baseline.log"]


@pytest.mark.parametrize("label", ["", "Baseline", "../x", "a/b", "a.b"])
def test_bad_label_is_refused(config: FactoryConfig, dirs: tuple[Path, Path], label: str) -> None:
    with pytest.raises(TestRunError, match="label"):
        run(config, dirs, FakeExecutor(), label=label)


def test_to_json_is_plain_json(config: FactoryConfig, dirs: tuple[Path, Path]) -> None:
    data = run(config, dirs, FakeExecutor(failing("ac_033"))).to_json()
    assert json.loads(json.dumps(data)) == data
    assert data["log"] == "runs/run-1/logs/PROJ-2/PROJ-3.baseline.log"
    assert data["passed"] is False
    assert data["tests"][1] == {"id": "@AC-033:unit", "result": "fail"}
    assert data["checks"] == {"lint": "pass", "typecheck": "pass", "build": "pass"}
    assert data["failures"][0]["name"] == "@AC-033:unit"


# --- refusals --------------------------------------------------------------------------


def test_container_mode_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, runtime={"orchestrator": "container"})
    executor = FakeExecutor()
    with pytest.raises(TestRunError, match="not supported in the MVP"):
        run(config, (tmp_path, tmp_path), executor)
    assert executor.commands == []


def test_missing_test_runner_section_is_refused(tmp_path: Path) -> None:
    config = make_config(tmp_path, test_runner=None)
    with pytest.raises(TestRunError, match="no test_runner section"):
        run(config, (tmp_path, tmp_path), FakeExecutor())


def test_missing_worktree_is_refused(config: FactoryConfig, tmp_path: Path) -> None:
    with pytest.raises(TestRunError, match="worktree"):
        run(config, (tmp_path / "missing", tmp_path), FakeExecutor())


# --- config ----------------------------------------------------------------------------


def test_config_needs_a_placeholder(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"must contain \{name\} or \{tag\}"):
        make_config(tmp_path, {**RUNNER, "test_command": "cargo test"})


def test_config_rejects_a_bad_regex(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not a valid regex"):
        make_config(tmp_path, {**RUNNER, "tests_ran_regex": "("})


def test_config_needs_all_three_checks(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"checks\.build"):
        make_config(tmp_path, {**RUNNER, "checks": {"lint": "a", "typecheck": "b"}})


def test_config_defaults(tmp_path: Path) -> None:
    runner = make_config(
        tmp_path, {"test_command": "t {tag}", "checks": RUNNER["checks"]}
    ).test_runner
    assert runner is not None
    assert runner.timeout_seconds == 900 and runner.network == "none"
    assert runner.tests_ran_regex is None


# --- {files}: only the tagged test files (decision 0084) -------------------------------

FILES_RUNNER: dict[str, Any] = {**RUNNER, "test_command": "pytest {files} -k {name}"}


def _git_worktree(worktree: Path, files: dict[str, str]) -> None:
    subprocess.run(["git", "init", "-q", str(worktree)], check=True)
    for rel, text in files.items():
        path = worktree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))


def test_files_placeholder_gets_only_the_tagged_test_files(tmp_path: Path) -> None:
    config = make_config(tmp_path, FILES_RUNNER)
    worktree = config.worktrees_dir(RUN) / "PROJ-2"
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    _git_worktree(
        worktree,
        {
            "tests/test_convert.py": "# @AC-007:unit\nfrom app import convert\n",
            "tests/test_cache.py": "# @AC-007\n# @AC-033:unit\n",
            "tests/test_audit.py": "# @AC-070\nfrom app.audit import log\n",  # a later task
            "src/app.py": "# @AC-007 is not a test file\n",
        },
    )
    executor = FakeExecutor()
    result = run(config, (worktree, snapshot), executor)
    assert [c.script for c in executor.commands][len(CHECKS) :] == [
        "pytest tests/test_convert.py -k ac_007__unit__",
        "pytest tests/test_cache.py -k ac_033__unit__",
        "pytest tests/test_cache.py tests/test_convert.py -k ac_007__",
    ]
    assert result.passed


def test_files_placeholder_with_no_tagged_file_fails_without_a_container(
    tmp_path: Path,
) -> None:
    config = make_config(tmp_path, FILES_RUNNER)
    worktree = config.worktrees_dir(RUN) / "PROJ-2"
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    _git_worktree(worktree, {"tests/test_other.py": "# @AC-0071\n"})
    executor = FakeExecutor()
    result = run(config, (worktree, snapshot), executor, task=make_task(TestId("AC-007")))
    assert len(executor.commands) == len(CHECKS)
    assert result.tests == {"@AC-007": "fail"}
    assert "no test file under the test paths holds the tag @AC-007" in result.failure_summary()
    assert "no tagged test file" in result.log_path.read_text(encoding="utf-8")


def test_render_test_command_quotes_files() -> None:
    files = ["tests/a b.py", "tests/c.py"]
    assert render_test_command("pytest {files} -k {name}", TestId("AC-1"), files) == (
        "pytest 'tests/a b.py' tests/c.py -k ac_1__"
    )
    with pytest.raises(TestRunError):
        render_test_command("pytest {files}", TestId("AC-1"))
