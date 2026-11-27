"""The orchestrator's formatter runs (decisions 0094, 0100).

``test_runner.format_tests`` formats a stage-4 round's test files, and
``test_runner.format_code`` formats an implementer or fix session's changed code, both
before the orchestrator commits. Agent output is then always formatter-clean, so a
pack's own ``cargo fmt --check`` (CI, release checklist) passes without agent retries.

:func:`format_files` runs one command in a ``builder.image`` container with the worktree
at ``/workspace``. ``{files}`` becomes the target files that match
``test_runner.format_globs`` (shell-quoted). A formatter may touch more than it was given:
``rustfmt src/lib.rs`` also formats every module file ``lib.rs`` declares. So every
file that was unchanged before the run, is not a target, and changed during it is put
back to ``HEAD``. The formatter never changes a file outside the session's own.
"""

from __future__ import annotations

import fnmatch
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from factory.agents import builder_image
from factory.config import FactoryConfig
from factory.rpi.test_runner import ContainerCommand, ContainerExecutor, DockerExecutor, Mount

#: Event when the orchestrator formatted files.
FORMATTED_EVENT = "files_formatted"


@dataclass(frozen=True)
class FormatResult:
    """What one formatter run did. ``problems`` is empty when it passed or did not run."""

    ran: bool
    files: tuple[str, ...] = ()
    restored: tuple[str, ...] = ()
    problems: tuple[str, ...] = field(default=())


def format_targets(config: FactoryConfig, worktree: Path, files: Sequence[str]) -> list[str]:
    """The existing files of ``files`` that match ``test_runner.format_globs``, in order."""
    runner = config.test_runner
    globs = runner.format_globs if runner is not None else ["*"]
    out: list[str] = []
    for rel in dict.fromkeys(files):
        name = PurePosixPath(rel).name
        if not (worktree / rel).is_file():
            continue
        if any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g) for g in globs):
            out.append(rel)
    return out


def format_files(
    config: FactoryConfig,
    worktree: Path,
    files: Sequence[str],
    command: str | None,
    *,
    executor: ContainerExecutor | None = None,
) -> FormatResult:
    """Run ``command`` on ``files`` (see the module docstring); nothing when it is ``None``."""
    runner = config.test_runner
    if command is None or runner is None:
        return FormatResult(ran=False)
    targets = format_targets(config, worktree, files)
    if not targets:
        return FormatResult(ran=False)
    before = _changed(worktree)
    script = command.replace("{files}", " ".join(shlex.quote(f) for f in targets))
    out = (executor or DockerExecutor(name_prefix="factory-format")).run(
        ContainerCommand(
            image=config.builder.image,
            mounts=(Mount(worktree, builder_image.WORKSPACE, read_only=False),),
            script=script,
            network=runner.network,
            timeout_seconds=runner.timeout_seconds,
        )
    )
    extra = sorted(_changed(worktree) - before - set(targets))
    if extra:
        _git(worktree, "checkout", "HEAD", "--", *extra)
    if out.timed_out or out.exit_code != 0:
        status = "timed out" if out.timed_out else f"exit {out.exit_code}"
        tail = out.output.strip().splitlines()[-5:]
        problem = f"formatter failed ({status}): " + " | ".join(tail)
        return FormatResult(
            ran=True, files=tuple(targets), restored=tuple(extra), problems=(problem,)
        )
    return FormatResult(ran=True, files=tuple(targets), restored=tuple(extra))


def _changed(worktree: Path) -> set[str]:
    """Paths that differ from ``HEAD`` (tracked changes only; untracked files are new)."""
    done = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=no"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:  # not a git worktree: nothing to compare or restore
        return set()
    return {entry[3:] for entry in done.stdout.split("\0") if len(entry) > 3}


def _git(worktree: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=worktree, capture_output=True, text=True, check=True)


__all__ = ["FORMATTED_EVENT", "FormatResult", "format_files", "format_targets"]
