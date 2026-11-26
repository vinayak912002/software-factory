"""The verifier container's guard: the holdout test writer's reads and writes (decision 0087).

The holdout test writer (brief §7.6, §7.9) may read only the hidden scenarios at
``/holdout`` and the API contract at ``/api-contract``, and write only its tests under
``/verifier/tests``. Its tools are ``file_editor``, ``glob``, and ``grep``, with no
terminal (owner's choice), so every path it touches is in the tool call's input and is
checked here, after following symlinks.

One ``PreToolUse`` hook matches every tool (``*``). It allows ``finish`` and the three
tools on allowed paths, and blocks everything else, including a tool it does not know, so
a tool added to the session later is blocked until this guard reads it.

The builder guards (:mod:`factory.agents.guard_checks`) do not run here: their secrets
guard blocks every read under ``holdout/``, which is this session's whole input.

How the hook runs is as for the builder guards (:mod:`factory.agents.guards`): event JSON
on stdin, exit 2 with a deny JSON to block, exit 0 to allow, and every failure blocks.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TextIO

from pydantic import BaseModel, ConfigDict, Field, field_validator

from factory.agents import verifier_image
from factory.agents.guard_checks import EDIT_COMMANDS, Block, resolve_path

if TYPE_CHECKING:
    from openhands.sdk.hooks import HookConfig

#: The guard's name: its hook script is ``hooks/guard_verifier.py``.
GUARD = "verifier"
#: The holdout test writer's tools (OpenHands 1.62.0 names) and the SDK's finish tool.
FILE_EDITOR = "file_editor"
GLOB = "glob"
GREP = "grep"
FINISH = "finish"
HOLDOUT_TOOLS: frozenset[str] = frozenset({FILE_EDITOR, GLOB, GREP})
ALLOWED_TOOLS: frozenset[str] = HOLDOUT_TOOLS | {FINISH}
#: Seconds the SDK waits for the hook; a timed-out hook does not block (see ``guards``).
HOOK_TIMEOUT_SECONDS = 30

_GLOB_CHARS = "*?["


class VerifierPolicy(BaseModel):
    """What the holdout test writer may touch: absolute Linux folders in the container.

    ``read_roots`` may be read (``file_editor view``, ``glob``, ``grep``); ``write_roots``
    may be read and written. ``read_files`` are single files that may be read: the
    session's own bundle, which its instruction names. ``cwd`` is where relative paths
    start: the tests folder.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    read_roots: tuple[str, ...] = Field(min_length=1)
    write_roots: tuple[str, ...] = Field(min_length=1)
    read_files: tuple[str, ...] = ()
    cwd: str

    @field_validator("read_roots", "write_roots", "read_files")
    @classmethod
    def _absolute(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            parts = PurePosixPath(value).parts
            if not value.startswith("/") or value == "/" or ".." in parts or "\\" in value:
                raise ValueError(f"{value!r} must be an absolute folder below /")
        return values


def holdout_policy(*, bundle_file: str | None = None) -> VerifierPolicy:
    """The holdout test writer's policy: read ``/holdout`` and ``/api-contract`` (and its
    bundle file, when given), write ``/verifier/tests``."""
    return VerifierPolicy(
        read_roots=(verifier_image.HOLDOUT, verifier_image.API_CONTRACT),
        write_roots=(verifier_image.TESTS,),
        read_files=(bundle_file,) if bundle_file else (),
        cwd=verifier_image.TESTS,
    )


def write_policy(policy: VerifierPolicy, path: Path) -> Path:
    """Write ``policy`` as JSON, atomically, and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(policy.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(path)
    return path


def load_policy(path: Path) -> VerifierPolicy:
    return VerifierPolicy.model_validate_json(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- the check


def _real(folder: str) -> Path:
    return Path(os.path.realpath(folder))


def _inside(path: Path, roots: Sequence[str]) -> bool:
    return any(path == _real(r) or path.is_relative_to(_real(r)) for r in roots)


def _block(rule: str, reason: str, *paths: str) -> Block:
    return Block(GUARD, rule, reason, tuple(paths))


def _where(policy: VerifierPolicy) -> str:
    return ", ".join([*policy.read_roots, *policy.write_roots])


def _check_read(policy: VerifierPolicy, raw: str, cwd: Path) -> Block | None:
    path = resolve_path(raw, cwd)
    if _inside(path, (*policy.read_roots, *policy.write_roots)):
        return None
    if path in {_real(f) for f in policy.read_files}:
        return None
    return _block(
        "read-outside",
        f"reading {raw} is blocked; this session may read only {_where(policy)}",
        raw,
    )


def _check_write(policy: VerifierPolicy, raw: str, cwd: Path) -> Block | None:
    path = resolve_path(raw, cwd)
    if _inside(path, policy.write_roots) and path not in {_real(r) for r in policy.write_roots}:
        return None
    return _block(
        "write-outside",
        f"writing {raw} is blocked; this session may write only below "
        f"{', '.join(policy.write_roots)}",
        raw,
    )


def _glob_base(pattern: str) -> str:
    """The folder a glob pattern starts in: its parts before the first glob character."""
    parts = PurePosixPath(pattern).parts
    fixed: list[str] = []
    for part in parts:
        if any(c in part for c in _GLOB_CHARS):
            break
        fixed.append(part)
    return str(PurePosixPath(*fixed)) if fixed else "."


def _string(tool_input: Mapping[str, Any], key: str) -> str | None:
    value = tool_input.get(key)
    return value if isinstance(value, str) and value else None


def check_verifier(
    policy: VerifierPolicy, tool_name: str, tool_input: Mapping[str, Any]
) -> Block | None:
    """Block a tool call of the holdout test writer that reaches outside its folders."""
    cwd = _real(policy.cwd)
    if tool_name == FINISH:
        return None
    if tool_name not in HOLDOUT_TOOLS:
        return _block("tool-not-allowed", f"the {tool_name} tool is not allowed in this session")
    if tool_name == FILE_EDITOR:
        raw = _string(tool_input, "path")
        if raw is None:
            return _block("no-path", "file_editor needs a path")
        if tool_input.get("command") in EDIT_COMMANDS:
            return _check_write(policy, raw, cwd)
        return _check_read(policy, raw, cwd)
    base = _string(tool_input, "path") or policy.cwd
    block = _check_read(policy, base, cwd)
    if block is not None:
        return block
    if tool_name == GLOB:
        pattern = _string(tool_input, "pattern") or "*"
        if ".." in PurePosixPath(pattern.replace("\\", "/")).parts:
            return _block("read-outside", f"glob pattern {pattern} may not use '..'", pattern)
        start = resolve_path(base, cwd)
        return _check_read(policy, _glob_base(pattern.replace("\\", "/")), start)
    include = _string(tool_input, "include")
    if include is not None and ("/" in include or "\\" in include or ".." in include):
        return _block("read-outside", f"grep include {include} must be a file-name glob", include)
    return None


# --------------------------------------------------------------------------- hook


def _join(args: Sequence[str]) -> str:
    return subprocess.list2cmdline(list(args)) if os.name == "nt" else shlex.join(args)


def hook_command(
    *,
    python: str = verifier_image.PYTHON,
    hooks_dir: str = verifier_image.HOOKS,
    policy_path: str = verifier_image.GUARD_POLICY,
) -> str:
    """The guard's shell command. ``|| exit 2`` turns any failure into a block."""
    script = f"{hooks_dir.rstrip('/')}/guard_{GUARD}.py"
    return _join([python, "-I", script, "--policy", policy_path]) + " || exit 2"


def verifier_hook_config(
    *,
    python: str = verifier_image.PYTHON,
    hooks_dir: str = verifier_image.HOOKS,
    policy_path: str = verifier_image.GUARD_POLICY,
    timeout: int = HOOK_TIMEOUT_SECONDS,
) -> HookConfig:
    """The ``HookConfig`` with the one verifier guard on every tool (matcher ``*``)."""
    from openhands.sdk.hooks import HookConfig, HookDefinition, HookMatcher

    command = hook_command(python=python, hooks_dir=hooks_dir, policy_path=policy_path)
    return HookConfig(
        pre_tool_use=[
            HookMatcher(
                matcher="*",
                hooks=[HookDefinition(name=f"guard_{GUARD}", command=command, timeout=timeout)],
            )
        ]
    )


def run_verifier_hook(
    argv: Sequence[str], stdin: TextIO | None = None, stdout: TextIO | None = None
) -> int:
    """The body of ``hooks/guard_verifier.py``: 0 allows, 2 blocks. Every error blocks."""
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    block: Block | None
    try:
        if len(argv) != 2 or argv[0] != "--policy" or not argv[1]:
            raise ValueError("usage: guard_verifier.py --policy <policy.json>")
        policy = load_policy(Path(argv[1]))
        event: Any = json.loads(stdin.read())
        if not isinstance(event, dict):
            raise ValueError("hook event is not a JSON object")
        if event.get("event_type") != "PreToolUse":
            return 0
        tool_name, tool_input = event.get("tool_name"), event.get("tool_input") or {}
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
            raise ValueError("hook event has no tool_name or tool_input")
        block = check_verifier(policy, tool_name, tool_input)
    except Exception as exc:
        block = _block(
            "internal-error", f"guard_{GUARD} could not check this action, so it is blocked: {exc}"
        )
    if block is None:
        return 0
    deny = {**block.as_json(), "decision": "deny", "reason": f"[guard_{GUARD}] {block.reason}"}
    stdout.write(json.dumps(deny, ensure_ascii=False) + "\n")
    stdout.flush()
    return 2


__all__ = [
    "ALLOWED_TOOLS",
    "GUARD",
    "HOLDOUT_TOOLS",
    "VerifierPolicy",
    "check_verifier",
    "holdout_policy",
    "hook_command",
    "load_policy",
    "run_verifier_hook",
    "verifier_hook_config",
    "write_policy",
]
