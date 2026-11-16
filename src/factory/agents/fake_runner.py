"""A scripted :class:`~factory.agents.runner.AgentRunner` for tests (brief §11).

Scripts are keyed by ``(task_id, role, attempt)``. The attempt is not a parameter of
``run_session``: the fake counts calls per ``(task_id, role)``, so the first call for a
pair is attempt 1, the second attempt 2, and so on. Research, plan, critique, and
implement sessions of one task are therefore scripted separately, and a retry gets its
own result.

A script value is a :class:`SessionResult`, or a :class:`FakeSession` when the session
should also edit files. Edits are written under the runner's ``workdir`` (the worktree
under test) before the result is returned, and their paths are added to
``files_changed``. The fake does not enforce edit guards; those are container hooks.

Each call is recorded in :attr:`FakeAgentRunner.calls` with a copy of the bundle as it
was when the session started, because the next session of the step writes over the
bundle file (decision 0048).

Script mistakes raise :class:`ScriptError` instead of returning a result, so a broken
test fails loudly: a missing script (:class:`ScriptMissingError`), structured output that
does not match the requested schema, or an edit outside ``workdir``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from factory.agents.runner import ModelSpec, SessionResult
from factory.db.models import Role, SessionStatus

ScriptKey = tuple[str, Role, int]
"""``(task_id, role, attempt)``; attempts start at 1."""


class ScriptError(Exception):
    """A fake session's script is missing or does not fit the call."""


class ScriptMissingError(ScriptError, LookupError):
    """No script for this ``(task_id, role, attempt)``."""

    def __init__(self, key: ScriptKey) -> None:
        self.key = key
        task_id, role, attempt = key
        super().__init__(f"no script for task {task_id!r}, role {role!s}, attempt {attempt}")


@dataclass(frozen=True)
class FakeSession:
    """A scripted result plus file edits: relative path to new text, or ``None`` to delete."""

    result: SessionResult
    edits: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class FakeCall:
    """One ``run_session`` call, recorded for assertions."""

    role: Role
    context_bundle_path: Path
    task_id: str
    model: ModelSpec
    output_schema: type[BaseModel] | None
    attempt: int
    #: The bundle's JSON when the session started; ``None`` if it was not a JSON file.
    bundle: dict[str, Any] | None = None


class FakeAgentRunner:
    """Returns scripted results. Makes no model calls and needs no network."""

    def __init__(
        self,
        scripts: Mapping[ScriptKey, SessionResult | FakeSession],
        workdir: Path | None = None,
    ) -> None:
        self._scripts: dict[ScriptKey, FakeSession] = {
            key: value if isinstance(value, FakeSession) else FakeSession(value)
            for key, value in scripts.items()
        }
        self._workdir = workdir
        self._attempts: dict[tuple[str, Role], int] = {}
        self._used: set[ScriptKey] = set()
        self.calls: list[FakeCall] = []

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        role = Role(role)
        attempt = self._attempts.get((task_id, role), 0) + 1
        self._attempts[(task_id, role)] = attempt
        self.calls.append(
            FakeCall(
                role,
                context_bundle_path,
                task_id,
                model,
                output_schema,
                attempt,
                _read_bundle(context_bundle_path),
            )
        )

        key: ScriptKey = (task_id, role, attempt)
        script = self._scripts.get(key)
        if script is None:
            raise ScriptMissingError(key)
        self._used.add(key)

        result = script.result
        structured = _check_output(key, result, output_schema)
        if script.edits:
            self._apply_edits(key, script.edits)
        files_changed = sorted(set(result.files_changed) | set(script.edits))
        return result.model_copy(
            update={"structured_output": structured, "files_changed": files_changed}
        )

    def unused_scripts(self) -> list[ScriptKey]:
        """Scripts never called, so a test can assert every scripted session ran."""
        return sorted(self._scripts.keys() - self._used)

    def _apply_edits(self, key: ScriptKey, edits: Mapping[str, str | None]) -> None:
        if self._workdir is None:
            raise ScriptError(f"{_label(key)}: script has file edits but the runner has no workdir")
        root = self._workdir.resolve()
        targets: list[tuple[Path, str | None]] = []
        for rel, text in edits.items():
            target = (root / rel).resolve()
            if Path(rel).is_absolute() or not target.is_relative_to(root) or target == root:
                raise ScriptError(f"{_label(key)}: edit path {rel!r} is outside the workdir")
            targets.append((target, text))
        for target, text in targets:
            if text is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")


def _read_bundle(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _check_output(
    key: ScriptKey, result: SessionResult, schema: type[BaseModel] | None
) -> dict[str, object] | None:
    """Validate scripted structured output against the schema the caller asked for."""
    output = result.structured_output
    if schema is None:
        if output is not None:
            raise ScriptError(f"{_label(key)}: structured output scripted but no schema asked")
        return None
    if output is None:
        if result.status == SessionStatus.DONE:
            raise ScriptError(f"{_label(key)}: done session needs structured output for {schema}")
        return None
    try:
        return schema.model_validate(output).model_dump(mode="json")
    except ValidationError as exc:
        raise ScriptError(f"{_label(key)}: structured output does not match {schema}") from exc


def _label(key: ScriptKey) -> str:
    task_id, role, attempt = key
    return f"script ({task_id!r}, {role!s}, {attempt})"
