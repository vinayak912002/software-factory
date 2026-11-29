"""The test runner: a task's locked tests and checks, run as code in the builder (§7.15).

No agent is involved. For each check (lint, typecheck, build) and then each of the task's
test IDs, the runner starts one builder container that runs one command from
``factory.yaml`` ``test_runner`` (decision 0033). The container mounts the story's
worktree at ``/workspace`` and the pack snapshot read-only at ``/pack``. It gets no
bundle, because no session runs in it. Its root filesystem is read-only, with tmpfs for
``HOME`` and ``/tmp``, and it never gets secrets or the Docker socket (§9).

A command with ``{files}`` gets only the test files that hold the test ID's tag
(decision 0084), so a test module for a later task, whose code does not exist yet, is
never collected. A test ID whose tag is in no test file fails without starting a container.

The full output goes to one log under ``config.logs_dir(run_id)``. The result holds
pass/fail per test ID and per check, plus a short failure summary for the next bundle.
Each failure is fingerprinted through a :data:`Fingerprinter` (the §7.10 interface);
the default is :func:`factory.checks.fingerprints.error_fingerprint` (decision 0043).

Running again with the same label rewrites the same log, so a rerun node is safe (§7.1).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from factory.agents import builder_image
from factory.agents.guard_checks import DEFAULT_TEST_PATHS, matches_entries
from factory.checks.fingerprints import error_fingerprint
from factory.config import FactoryConfig, TestRunnerConfig
from factory.jira.plan_loader import Task, TestId

#: The checks every task runs, in this order (§7.8 ``verified.checks``).
CHECKS: tuple[str, ...] = ("lint", "typecheck", "build")
#: How many trailing output lines a failure summary keeps.
EXCERPT_LINES = 40

Result = Literal["pass", "fail"]
#: Turns a failure's output into a fingerprint (§7.10).
Fingerprinter = Callable[[str], str]

_LABEL = re.compile(r"[a-z0-9][a-z0-9-]*")


class TestRunError(Exception):
    """The test runner cannot run: no ``test_runner`` config, a bad label or path, etc."""

    __test__ = False


def filter_name(test_id: TestId) -> str:
    """The ``{name}`` value for a test ID (decision 0033).

    ``@AC-007:unit`` → ``ac_007__unit__`` and ``@AC-007`` → ``ac_007__``. A test written
    for ``@AC-007:unit`` has a name containing ``ac_007__unit__``. The double underscores
    end each part, so ``ac_7__`` never matches ``ac_70__…`` and ``unit__`` never matches
    ``unit_io__``. As a substring filter, ``ac_007__`` selects every slice of the AC.
    """
    number = test_id.ac_id.removeprefix("AC-")
    name = f"ac_{number}__"
    if test_id.slice:
        name += test_id.slice.replace("-", "_") + "__"
    return name


def tag_pattern(test_id: TestId) -> re.Pattern[str]:
    """The regex for ``test_id``'s tag in a test file's text.

    ``@AC-001`` also matches ``@AC-001:unit``; ``@AC-001:unit`` never ``@AC-001:unit_io``.
    """
    end = r"(?!\d)" if test_id.slice is None else r"(?![\w-])"
    return re.compile(re.escape(str(test_id)) + end)


def _git_lines(worktree: Path, *args: str) -> list[str]:
    done = subprocess.run(
        ["git", *args],
        cwd=worktree,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return [line for line in done.stdout.split("\0") if line]


def list_test_files(worktree: Path, test_paths: Sequence[str] = DEFAULT_TEST_PATHS) -> list[str]:
    """Every file in the worktree (tracked, or untracked and not ignored) under the test paths."""
    listed = _git_lines(worktree, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted(
        rel
        for rel in dict.fromkeys(listed)
        if matches_entries(rel, test_paths) and (worktree / rel).is_file()
    )


def tagged_test_files(
    worktree: Path, test_id: TestId, test_paths: Sequence[str] = DEFAULT_TEST_PATHS
) -> list[str]:
    """The test files (worktree-relative, sorted) whose text holds ``test_id``'s tag."""
    tag = tag_pattern(test_id)
    return [
        rel
        for rel in list_test_files(worktree, test_paths)
        if tag.search((worktree / rel).read_text(encoding="utf-8", errors="replace"))
    ]


def render_test_command(template: str, test_id: TestId, files: Sequence[str] = ()) -> str:
    """``template`` with ``{name}``, ``{tag}``, and ``{files}`` replaced by shell-quoted values.

    ``{files}`` becomes ``files``, each quoted, joined by spaces; it needs at least one.
    """
    if "{files}" in template:
        if not files:
            raise TestRunError(f"{{files}} for {test_id} needs at least one test file")
        template = template.replace("{files}", " ".join(shlex.quote(f) for f in files))
    return template.replace("{name}", shlex.quote(filter_name(test_id))).replace(
        "{tag}", shlex.quote(str(test_id))
    )


# --- container seam --------------------------------------------------------------------


@dataclass(frozen=True)
class Mount:
    """A bind mount: a host folder (``pathlib``) at a Linux path in the container."""

    source: Path
    target: str
    read_only: bool


@dataclass(frozen=True)
class ContainerCommand:
    """One command to run in a fresh builder container under ``sh -c``."""

    image: str
    mounts: tuple[Mount, ...]
    script: str
    network: str
    timeout_seconds: int
    workdir: str = builder_image.WORKSPACE
    #: Variable names passed as ``--env NAME``: Docker copies each value from its own
    #: environment, so no value is ever on the command line (staging, decision 0085).
    env_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContainerOutput:
    """Exit code (``None`` on timeout) and the combined stdout and stderr."""

    exit_code: int | None
    output: str
    timed_out: bool = False


class ContainerExecutor(Protocol):
    def run(self, command: ContainerCommand) -> ContainerOutput: ...


def _mount_arg(mount: Mount) -> str:
    source = str(mount.source.resolve())
    if "," in source or "=" in source:
        raise TestRunError(f"cannot bind-mount {source}: ',' and '=' break --mount")
    arg = f"type=bind,source={source},target={mount.target}"
    return arg + ",readonly" if mount.read_only else arg


#: Docker's tmpfs default is ``noexec``; build tools run helpers from HOME and /tmp, and
#: /workspace is executable anyway, so only setuid is turned off (decision 0033).
_TMPFS = "rw,exec,nosuid"


def docker_run_args(command: ContainerCommand, name: str) -> list[str]:
    """The ``docker run`` argument list for ``command``.

    ``--mount`` takes the host path as given by :mod:`pathlib`, so a Windows path such as
    ``D:\\repos\\...`` works with Docker Desktop, as a Linux path does with Docker Engine.
    """
    args = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--read-only",
        "--tmpfs",
        f"{builder_image.TMP}:{_TMPFS}",
        "--tmpfs",
        f"{builder_image.HOME}:{_TMPFS},uid={builder_image.UID},gid={builder_image.GID},mode=0700",
        "--network",
        command.network,
        "--user",
        builder_image.USER,
        "--workdir",
        command.workdir,
        "--env",
        f"PATH={builder_image.TEST_RUN_PATH}",
    ]
    for env_name in command.env_names:
        args += ["--env", env_name]
    for mount in command.mounts:
        args += ["--mount", _mount_arg(mount)]
    return [*args, command.image, "sh", "-c", command.script]


class DockerExecutor:
    """Runs a :class:`ContainerCommand` with the ``docker`` CLI on the local engine."""

    def __init__(self, name_prefix: str = "factory-test") -> None:
        self.name_prefix = name_prefix

    def run(self, command: ContainerCommand) -> ContainerOutput:
        name = f"{self.name_prefix}-{uuid.uuid4().hex[:12]}"
        args = docker_run_args(command, name)
        try:
            done = subprocess.run(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=command.timeout_seconds,
                check=False,
                env={**os.environ, "MSYS_NO_PATHCONV": "1"},
            )
        except subprocess.TimeoutExpired as exc:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
            partial = exc.output.decode("utf-8", "replace") if exc.output else ""
            return ContainerOutput(exit_code=None, output=partial, timed_out=True)
        return ContainerOutput(
            exit_code=done.returncode, output=done.stdout.decode("utf-8", "replace")
        )


# --- results ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Failure:
    """One failed test ID or check, for the next bundle and for fingerprint counting."""

    kind: Literal["test", "check"]
    name: str
    excerpt: str
    fingerprint: str


@dataclass(frozen=True)
class TestRunResult:
    """What a test run produced. ``log_relpath`` is relative to ``workspace_root``."""

    __test__ = False

    log_path: Path
    log_relpath: str
    tests: dict[str, Result]
    checks: dict[str, Result]
    failures: tuple[Failure, ...] = field(default=())

    @property
    def passed(self) -> bool:
        return not self.failures

    def failure_summary(self) -> str:
        """A short text of every failure, with its last output lines."""
        if not self.failures:
            return "All tests and checks passed."
        parts = []
        for f in self.failures:
            parts.append(
                f"{f.kind} {f.name} failed (fingerprint {f.fingerprint[:12]}):\n{f.excerpt}"
            )
        return "\n\n".join(parts)

    def to_json(self) -> dict[str, Any]:
        """Plain JSON values, for run state and handoff records (§7.1, §7.8)."""
        return {
            "log": self.log_relpath,
            "passed": self.passed,
            "tests": [{"id": k, "result": v} for k, v in self.tests.items()],
            "checks": dict(self.checks),
            "failures": [
                {"kind": f.kind, "name": f.name, "fingerprint": f.fingerprint, "excerpt": f.excerpt}
                for f in self.failures
            ],
        }


def _excerpt(output: str) -> str:
    lines = output.rstrip().splitlines()
    return "\n".join(lines[-EXCERPT_LINES:])


def _unique(test_ids: Iterable[TestId]) -> list[TestId]:
    seen: dict[str, TestId] = {}
    for test_id in test_ids:
        seen.setdefault(str(test_id), test_id)
    return list(seen.values())


def log_path(config: FactoryConfig, run_id: str, task: Task, label: str) -> Path:
    """``<runs>/<run>/logs/<story>/<task>.<label>.log``; ``label`` like ``baseline``."""
    if not _LABEL.fullmatch(label):
        raise TestRunError(f"label {label!r} must be lower-case letters, digits, and hyphens")
    folder = config.logs_dir(run_id) / task.story_key
    return folder / f"{task.key}.{label}.log"


#: The test ID a suite run reports in its ``tests`` (decision 0129).
SUITE_ID = "suite"


def run_suite_tests(
    config: FactoryConfig,
    *,
    run_id: str,
    story_key: str,
    worktree: Path,
    pack_snapshot: Path,
    label: str,
    executor: ContainerExecutor | None = None,
    fingerprinter: Fingerprinter = error_fingerprint,
) -> dict[str, Any] | None:
    """Run ``test_runner.suite_command`` once on ``worktree`` (decision 0129).

    The same container as a task's test run: ``builder.image``, the worktree at
    ``/workspace``, the pack read-only, ``test_runner.network``. The result has the shape
    of ``TestRunResult.to_json()``, with one test ``suite`` and no checks, so the merge
    gate judges it like the other runs. ``None`` when ``suite_command`` is not set.
    """
    runner = config.test_runner
    if runner is None or runner.suite_command is None:
        return None
    if not _LABEL.fullmatch(label):
        raise TestRunError(f"label {label!r} must be lower-case letters, digits, and hyphens")
    executor = executor or DockerExecutor()
    out = executor.run(
        ContainerCommand(
            image=config.builder.image,
            mounts=(
                Mount(worktree, builder_image.WORKSPACE, read_only=False),
                Mount(pack_snapshot, builder_image.PACK, read_only=True),
            ),
            script=runner.suite_command,
            network=runner.network,
            timeout_seconds=runner.timeout_seconds,
        )
    )
    result: Result = "fail" if out.timed_out or out.exit_code != 0 else "pass"
    status = "timed out" if out.timed_out else f"exit {out.exit_code}"
    path = config.logs_dir(run_id) / story_key / f"{story_key}.suite-{label}.log"
    _write_atomic(
        path,
        f"# suite run {run_id} {story_key} {label}\n\n=== suite: {runner.suite_command}\n"
        f"{out.output.rstrip()}\n=== suite: {result} ({status})\n",
    )
    failures: list[dict[str, Any]] = []
    if result == "fail":
        excerpt = _excerpt(out.output)
        failures.append(
            {
                "kind": "test",
                "name": SUITE_ID,
                "fingerprint": fingerprinter(excerpt),
                "excerpt": excerpt,
            }
        )
    return {
        "log": path.relative_to(config.workspace_root).as_posix(),
        "passed": result == "pass",
        "tests": [{"id": SUITE_ID, "result": result}],
        "checks": {},
        "failures": failures,
    }


def run_task_tests(
    task: Task,
    config: FactoryConfig,
    *,
    run_id: str,
    worktree: Path,
    pack_snapshot: Path,
    label: str,
    executor: ContainerExecutor | None = None,
    fingerprinter: Fingerprinter = error_fingerprint,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> TestRunResult:
    """Run ``task``'s checks and locked tests in the builder container and save the log.

    ``worktree`` is the story's worktree (from ``create_worktree``) and ``pack_snapshot``
    the folder ``snapshot_pack`` returned. ``label`` names the run within the task, such
    as ``baseline`` or ``attempt-2``; the same label rewrites the same log. With
    ``{files}`` in the command, the tagged test files are looked for under ``test_paths``.
    """
    if config.runtime.orchestrator != "host":
        raise TestRunError(
            "runtime.orchestrator 'container' is not supported in the MVP (decision 0033)"
        )
    runner = config.test_runner
    if runner is None:
        raise TestRunError("factory.yaml has no test_runner section (decision 0033)")
    for path, what in ((worktree, "worktree"), (pack_snapshot, "pack snapshot")):
        if not path.is_dir():
            raise TestRunError(f"{what} {path} is not a folder")
    executor = executor or DockerExecutor()
    mounts = (
        Mount(worktree, builder_image.WORKSPACE, read_only=False),
        Mount(pack_snapshot, builder_image.PACK, read_only=True),
    )
    path = log_path(config, run_id, task, label)

    log: list[str] = [f"# test run {run_id} {task.story_key} {task.key} {label}\n"]
    checks: dict[str, Result] = {}
    tests: dict[str, Result] = {}
    failures: list[Failure] = []

    def run_one(kind: Literal["test", "check"], name: str, script: str) -> Result:
        started = time.monotonic()
        out = executor.run(
            ContainerCommand(
                image=config.builder.image,
                mounts=mounts,
                script=script,
                network=runner.network,
                timeout_seconds=runner.timeout_seconds,
            )
        )
        result = _judge(kind, out, runner)
        elapsed = time.monotonic() - started
        status = "timed out" if out.timed_out else f"exit {out.exit_code}"
        log.append(f"\n=== {kind} {name}: {script}\n{out.output.rstrip()}\n")
        log.append(f"=== {kind} {name}: {result} ({status}, {elapsed:.1f}s)\n")
        if result == "fail":
            reason = f"timed out after {runner.timeout_seconds}s\n" if out.timed_out else ""
            if kind == "test" and out.exit_code == 0:
                reason = "the command exited 0 but tests_ran_regex did not match: no test ran\n"
            excerpt = reason + _excerpt(out.output)
            failures.append(Failure(kind, name, excerpt, fingerprinter(excerpt)))
        return result

    for check in CHECKS:
        checks[check] = run_one("check", check, getattr(runner.checks, check))
    wants_files = "{files}" in runner.test_command
    for test_id in _unique(task.test_ids):
        files = tagged_test_files(worktree, test_id, test_paths) if wants_files else []
        if wants_files and not files:
            excerpt = f"no test file under the test paths holds the tag {test_id}\n"
            log.append(f"\n=== test {test_id}: fail (no tagged test file)\n{excerpt}")
            failures.append(Failure("test", str(test_id), excerpt, fingerprinter(excerpt)))
            tests[str(test_id)] = "fail"
            continue
        command = render_test_command(runner.test_command, test_id, files)
        tests[str(test_id)] = run_one("test", str(test_id), command)

    _write_atomic(path, "".join(log))
    return TestRunResult(
        log_path=path,
        log_relpath=path.relative_to(config.workspace_root).as_posix(),
        tests=tests,
        checks=checks,
        failures=tuple(failures),
    )


def _judge(kind: str, out: ContainerOutput, runner: TestRunnerConfig) -> Result:
    if out.timed_out or out.exit_code != 0:
        return "fail"
    regex = runner.tests_ran_regex
    if kind == "test" and regex is not None and not re.search(regex, out.output, re.MULTILINE):
        return "fail"
    return "pass"


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)
