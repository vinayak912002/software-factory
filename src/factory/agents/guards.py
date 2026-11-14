"""The builder container's guards, wired as OpenHands ``PreToolUse`` hooks (decision 0032).

How a guard runs (OpenHands SDK 1.62.0, ``openhands/sdk/hooks/``):

1. Before each tool call, the SDK runs every hook whose matcher fits the tool's name, in
   order, as ``subprocess.Popen(command, shell=True)`` with the event JSON on stdin
   (``event_type``, ``tool_name``, ``tool_input`` = the action's ``model_dump()``).
2. **Only exit code 2 blocks** (``blocked = returncode == 2``), or a ``"decision": "deny"``
   on stdout. Each guard script prints a deny JSON and exits 2 to block, exits 0 to
   allow, and exits 2 on any failure. Each hook command ends in ``|| exit 2``, so even a
   missing interpreter blocks. A hook that times out is not blocked by the SDK, so the
   checks are kept fast (pure reading, no network).
3. The first block stops the remaining hooks. The agent receives the reason instead of
   the tool's result (``ConversationState.block_action``, then ``Agent`` skips the call).
4. The SDK records every hook run as a ``HookExecutionEvent`` in the conversation's
   events. :func:`guard_blocks_from_events` reads the blocked ones, the executor returns
   them in ``ExecutionOutcome.guard_blocks``, and ``OpenHandsAgentRunner`` writes each as
   a ``guard_blocked`` event (owner's choice: no files, so the agent cannot delete them).

Each session's :class:`~factory.agents.guard_checks.GuardPolicy` is a JSON file at
``builder_image.GUARD_POLICY``, inside the read-only bundle mount, so the agent can read
it but not change it. A missing or invalid policy blocks every guarded call.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO
from urllib.parse import urlsplit

from factory.agents import builder_image
from factory.agents.guard_checks import (
    DEFAULT_TEST_PATHS,
    GUARDS,
    Block,
    GuardPolicy,
    check,
)

if TYPE_CHECKING:
    from openhands.sdk.hooks import HookConfig

    from factory.config import FactoryConfig
    from factory.db.models import Role

#: ``events.kind`` of a blocked action.
GUARD_EVENT_KIND = "guard_blocked"
#: Seconds the SDK waits for one guard. A timed-out hook does not block, so keep it high
#: enough that a slow container start never lets an action through.
HOOK_TIMEOUT_SECONDS = 30
#: Longest string kept from a blocked call's input in its event row.
MAX_EVENT_TEXT = 2000

_SCRIPT_NAME = re.compile(r"guard_([a-z_]+)\.py")


# --------------------------------------------------------------------------- policy


def policy_for_session(
    config: FactoryConfig,
    *,
    editable: Sequence[str] = (),
    tests_locked: bool,
    block_test_runs: bool,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> GuardPolicy:
    """A policy whose allowed hosts are the LLM proxy and ``guards.package_registries``."""
    proxy_host = urlsplit(config.llm_proxy.url_for_containers).hostname
    hosts = [proxy_host.lower()] if proxy_host else []
    hosts += [h for h in config.guards.package_registries if h not in hosts]
    return GuardPolicy(
        workspace=builder_image.WORKSPACE,
        editable=tuple(editable),
        tests_locked=tests_locked,
        test_paths=tuple(test_paths),
        block_test_runs=block_test_runs,
        allowed_hosts=tuple(hosts),
    )


#: Roles that change app code under an approved plan; they may not run the tests (§7.7).
#: Plain role values, so the hook scripts never import the database models.
CODE_ROLES = frozenset({"implementer", "fix"})


def policy_for_role(
    config: FactoryConfig,
    role: Role,
    *,
    plan_files: Sequence[str] = (),
    tests_locked: bool = True,
    test_paths: Sequence[str] = DEFAULT_TEST_PATHS,
) -> GuardPolicy:
    """The policy for one builder-container session of ``role``.

    - implementer and fix: may edit only ``plan_files``, never locked tests, and may not
      run the test suite;
    - test writer: may edit ``test_paths`` until the tests are locked;
    - every other role (researcher, planner, critic, reviewers, diagnosis, retro): no
      edits in the workspace.
    """
    if role.value in CODE_ROLES:
        return policy_for_session(
            config,
            editable=plan_files,
            tests_locked=True,
            block_test_runs=True,
            test_paths=test_paths,
        )
    if role.value == "test_writer":
        return policy_for_session(
            config,
            editable=test_paths,
            tests_locked=tests_locked,
            block_test_runs=False,
            test_paths=test_paths,
        )
    return policy_for_session(
        config, tests_locked=tests_locked, block_test_runs=False, test_paths=test_paths
    )


def write_policy(policy: GuardPolicy, path: Path) -> Path:
    """Write ``policy`` as JSON, atomically, and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(policy.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(path)
    return path


def load_policy(path: Path) -> GuardPolicy:
    return GuardPolicy.model_validate_json(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- hook config


def _join(args: Sequence[str]) -> str:
    # Hooks run with shell=True where the conversation runs: /bin/sh in the builder
    # container, cmd.exe only in tests on a Windows host.
    return subprocess.list2cmdline(list(args)) if os.name == "nt" else shlex.join(args)


def hook_command(
    guard: str,
    *,
    python: str = builder_image.PYTHON,
    hooks_dir: str = builder_image.HOOKS,
    policy_path: str = builder_image.GUARD_POLICY,
) -> str:
    """The shell command of one guard. ``|| exit 2`` turns any failure into a block."""
    if guard not in GUARDS:
        raise ValueError(f"unknown guard {guard!r}; known: {', '.join(GUARDS)}")
    script = f"{hooks_dir.rstrip('/')}/guard_{guard}.py"
    return _join([python, "-I", script, "--policy", policy_path]) + " || exit 2"


def guard_hook_config(
    *,
    python: str = builder_image.PYTHON,
    hooks_dir: str = builder_image.HOOKS,
    policy_path: str = builder_image.GUARD_POLICY,
    timeout: int = HOOK_TIMEOUT_SECONDS,
) -> HookConfig:
    """The ``HookConfig`` that registers all five guards as ``PreToolUse`` hooks.

    Each guard gets one matcher, a ``/regex/`` of the tool names it checks, so a tool
    call starts only the guards that read it.
    """
    from openhands.sdk.hooks import HookConfig, HookDefinition, HookMatcher

    matchers = []
    for guard, (_, tools) in GUARDS.items():
        command = hook_command(guard, python=python, hooks_dir=hooks_dir, policy_path=policy_path)
        matchers.append(
            HookMatcher(
                matcher="/" + "|".join(re.escape(t) for t in sorted(tools)) + "/",
                hooks=[HookDefinition(name=f"guard_{guard}", command=command, timeout=timeout)],
            )
        )
    return HookConfig(pre_tool_use=matchers)


# --------------------------------------------------------------------------- hook script


def _deny(block: Block) -> str:
    return json.dumps(
        {**block.as_json(), "decision": "deny", "reason": f"[guard_{block.guard}] {block.reason}"},
        ensure_ascii=False,
    )


def _policy_arg(argv: Sequence[str]) -> Path:
    if len(argv) != 2 or argv[0] != "--policy" or not argv[1]:
        raise ValueError("usage: guard_<name>.py --policy <policy.json>")
    return Path(argv[1])


def run_hook(
    guard: str,
    argv: Sequence[str],
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """The body of a guard script: read the hook event, check it, return the exit code.

    Returns 0 to allow and 2 to block, printing the deny JSON. Every error blocks.
    """
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    block: Block | None
    try:
        policy = load_policy(_policy_arg(argv))
        event: Any = json.loads(stdin.read())
        if not isinstance(event, dict):
            raise ValueError("hook event is not a JSON object")
        if event.get("event_type") != "PreToolUse":
            return 0
        tool_name, tool_input = event.get("tool_name"), event.get("tool_input") or {}
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
            raise ValueError("hook event has no tool_name or tool_input")
        block = check(guard, policy, tool_name, tool_input)
    except Exception as exc:
        block = Block(
            guard if guard in GUARDS else "unknown",
            "internal-error",
            f"guard_{guard} could not check this action, so it is blocked: {exc}",
        )
    if block is None:
        return 0
    stdout.write(_deny(block) + "\n")
    stdout.flush()
    return 2


# --------------------------------------------------------------------------- events


def _shorten(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_EVENT_TEXT:
        return value[:MAX_EVENT_TEXT] + f"... [{len(value) - MAX_EVENT_TEXT} more characters]"
    if isinstance(value, dict):
        return {str(k): _shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v) for v in value]
    return value


def _hook_stdout(stdout: str) -> dict[str, Any]:
    try:
        data = json.loads(stdout)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def guard_blocks_from_events(events: Iterable[Any]) -> list[dict[str, Any]]:
    """One plain-JSON record per blocked ``PreToolUse`` hook run, in event order.

    Each holds ``guard``, ``rule``, ``reason``, ``paths``, ``tool_name``, ``tool_input``
    (long strings shortened) and ``action_id``. A block that did not come from a guard
    script's JSON (another hook, or a crash before it printed) is still recorded, with
    the guard read from the command and rule ``blocked``.
    """
    from openhands.sdk.event import HookExecutionEvent

    blocks: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, HookExecutionEvent) or not event.blocked:
            continue
        if str(getattr(event.hook_event_type, "value", event.hook_event_type)) != "PreToolUse":
            continue
        printed = _hook_stdout(event.stdout)
        script = _SCRIPT_NAME.search(event.hook_command)
        reason = printed.get("reason") or event.reason or event.stderr.strip() or "blocked"
        hook_input = event.hook_input or {}
        paths = printed.get("paths")
        blocks.append(
            {
                "guard": str(printed.get("guard") or (script.group(1) if script else "unknown")),
                "rule": str(printed.get("rule") or "blocked"),
                "reason": _shorten(str(reason)),
                "paths": [str(p) for p in paths] if isinstance(paths, list) else [],
                "tool_name": event.tool_name,
                "tool_input": _shorten(hook_input.get("tool_input", {})),
                "action_id": event.action_id,
            }
        )
    return blocks


__all__ = [
    "CODE_ROLES",
    "GUARD_EVENT_KIND",
    "HOOK_TIMEOUT_SECONDS",
    "guard_blocks_from_events",
    "guard_hook_config",
    "hook_command",
    "load_policy",
    "policy_for_role",
    "policy_for_session",
    "run_hook",
    "write_policy",
]
