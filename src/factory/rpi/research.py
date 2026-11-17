"""The researcher session of the RPI chain (brief §7.6, §7.15 step 2; decision 0064).

The research node of ``factory.rpi.nodes`` runs the session, saves it, and retries it.
This module holds what is the researcher's own:

- **Model.** The session runs on the tier ``factory.yaml`` gives the ``researcher`` role
  (``moderate`` in the template, §7.16), through ``ModelSpec.for_role``.
- **Read only.** The session gets the read-only file tools :data:`RESEARCH_TOOL_NAMES`
  (:func:`research_tools`) plus the spec MCP tools, and the guard policy
  :func:`research_policy`, which makes nothing editable. After the session the chain
  checks the files it changed (git when the worktree is snapshotted, and the runner's
  ``files_changed``): any change stops the task with ``STUCK-POLICY``
  (:func:`write_violation`).
- **The note.** :func:`check_research` validates the session's output as a
  :class:`~factory.rpi.schemas.ResearchNote` and runs :func:`check_research_note`:
  every ID and section resolves in the spec index, and every code file is one of the
  task's files or a path that exists in the worktree. A note that fails is refused and
  the step runs again with the problems in its bundle, up to
  ``limits.attempts_per_check`` tries (decision 0034).
- **Prompt.** ``factory/agents/prompts/researcher.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import policy_for_role
from factory.agents.runner import SessionResult
from factory.config import FactoryConfig
from factory.db.models import Role, StopCode
from factory.escalation.diagnosis import READ_ONLY_TOOL_NAMES
from factory.escalation.stop_codes import StopSignal
from factory.jira.plan_loader import Task
from factory.rpi.schemas import ResearchNote
from factory.spec import SpecIndex, SpecLookupError

if TYPE_CHECKING:
    from openhands.sdk import Tool

ROLE = Role.RESEARCHER
#: The only file tools a researcher session gets: the SDK tools whose annotations mark
#: them read-only (the diagnosis session's set, decision 0049). The spec tools come
#: through the MCP config.
RESEARCH_TOOL_NAMES: tuple[str, ...] = READ_ONLY_TOOL_NAMES
#: The ``detector`` of a stop raised because a read-only session changed files.
WRITE_DETECTOR = "check"


class ResearchError(Exception):
    """The researcher session's setup would give it write access."""


def check_research_tools(tool_names: Sequence[str]) -> None:
    """Raise :class:`ResearchError` unless every name is in :data:`RESEARCH_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(RESEARCH_TOOL_NAMES))
    if extra:
        raise ResearchError(f"researcher sessions are read-only; tools not allowed: {extra}")


def research_tools() -> list[Tool]:
    """The researcher's tool specs, for ``InProcessExecutor(tools_for_role=...)``.

    Importing each tool's class registers it with the SDK under its name.
    """
    from openhands.sdk import Tool
    from openhands.tools.gemini import ListDirectoryTool, ReadFileTool
    from openhands.tools.glob import GlobTool
    from openhands.tools.grep import GrepTool

    names = [tool.name for tool in (ReadFileTool, ListDirectoryTool, GlobTool, GrepTool)]
    check_research_tools(names)
    return [Tool(name=name) for name in names]


def research_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a researcher session: nothing is editable."""
    policy = policy_for_role(config, ROLE)
    if policy.editable:
        raise ResearchError(f"researcher policy allows edits: {list(policy.editable)}")
    return policy


def write_violation(role: Role, files: Sequence[str]) -> StopSignal | None:
    """``STUCK-POLICY`` when the read-only ``role``'s session changed ``files``."""
    changed = sorted(set(files))
    if not changed:
        return None
    return StopSignal(
        StopCode.POLICY,
        f"the read-only {role.value} changed {len(changed)} file(s): {', '.join(changed)}",
        WRITE_DETECTOR,
        {"role": role.value, "files": changed},
    )


# --- the note -----------------------------------------------------------------------------


def _safe_relative(path: str) -> bool:
    parts = path.split("/")
    return (
        bool(path)
        and "\\" not in path
        and not path.startswith("/")
        and ":" not in parts[0]
        and all(p not in ("", ".", "..") for p in parts)
    )


def check_research_note(
    note: ResearchNote, index: SpecIndex, task: Task, worktree: Path
) -> list[str]:
    """§7.15 step 2: every ID and section resolves; every path exists or is a task file."""
    problems: list[str] = []
    for ident in note.ids:
        try:
            index.get_by_id(ident)
        except SpecLookupError:
            problems.append(f"ID {ident} is not in the spec index")
    for section in note.sections:
        try:
            index.get_section(section.file, section.heading)
        except SpecLookupError:
            problems.append(f"section {section.file}#{section.heading} is not in the spec index")
    root = worktree.resolve()
    for path in note.code_files:
        if path in task.files:
            continue
        if not _safe_relative(path):
            problems.append(f"code file {path!r} is not a relative path inside the worktree")
            continue
        target = (root / path).resolve()
        if not target.is_relative_to(root) or not target.exists():
            problems.append(f"code file {path} does not exist and is not one of the task's files")
    return problems


@dataclass(frozen=True)
class ResearchCheck:
    """The outcome of the code checks on one researcher session's output.

    ``note`` is set only when there are no ``problems``.
    """

    note: ResearchNote | None
    problems: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return self.note is not None


def check_research(
    result: SessionResult, *, index: SpecIndex, task: Task, worktree: Path
) -> ResearchCheck:
    """Validate ``result``'s output as a :class:`ResearchNote` and run the note checks."""
    if result.structured_output is None:
        return ResearchCheck(None, ("session returned no structured output",))
    try:
        note = ResearchNote.model_validate(result.structured_output)
    except ValidationError as error:
        problems = tuple(
            f"research note {'.'.join(str(p) for p in e['loc']) or 'output'}: {e['msg']}"
            for e in error.errors()
        )
        return ResearchCheck(None, problems)
    found = check_research_note(note, index, task, worktree)
    if found:
        return ResearchCheck(None, tuple(found))
    return ResearchCheck(note, ())


__all__ = [
    "RESEARCH_TOOL_NAMES",
    "ROLE",
    "WRITE_DETECTOR",
    "ResearchCheck",
    "ResearchError",
    "check_research",
    "check_research_note",
    "check_research_tools",
    "research_policy",
    "research_tools",
    "write_violation",
]
