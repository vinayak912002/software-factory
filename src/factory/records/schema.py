"""The session handoff record (brief §7.8; decision 0036).

Every session, including a failed one, ends with one :class:`SessionRecord`:

- ``session`` names it: ``<run>/<story>/<task>/<role>/<attempt>``, where ``<run>`` is the
  ``runs.id`` UUID, ``<story>`` and ``<task>`` are Jira keys, and ``<task>`` is ``-`` for a
  story-level session (test writer, test reviewer). :func:`parse_session` reads it.
- ``verified`` is filled by the orchestrator from tool output only.
- ``agentNotes`` is filled by the agent. :class:`AgentNotes` validates it on its own.

A :class:`SessionRecord` also checks the agent's notes against ``verified``: a note naming
a file that is not in ``filesChanged``, or a test tag (``@AC-xxx``) that is not in
``tests``, fails validation. :func:`unverified_references` returns those references, for
a caller that wants to flag them rather than raise.

When a story's records grow long, older ones are trimmed (§7.8; E1-S7-T2):
:meth:`SessionRecord.trimmed` keeps only ``session``, ``status``, ``verified.commit``,
``verified.filesChanged``, and ``agentNotes.followUps``. A trimmed record has no
``tests``, so a kept follow-up may name a test that ran; :func:`trimmed_record` reads one
back without the reference check. Every other check still runs.

Field names on the wire are the brief's camelCase (``filesChanged``, ``costUsd``,
``agentNotes``, ``followUps``, ``openQuestions``). Python code may use either spelling.
Every model forbids extra keys and is frozen.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from factory.db.models import Role, SessionStatus

#: ``<task>`` in a story-level session's name.
NO_TASK = "-"

#: Validation context key that skips the reference check, for trimmed records only.
_TRIMMED = "trimmed"

_JIRA_KEY = re.compile(r"[A-Z][A-Z0-9_]*-[1-9]\d*")
#: A task: a Jira key, or a rebuild round's fix task ``<story>-R<n>`` (decision 0137).
_TASK_KEY = re.compile(r"[A-Z][A-Z0-9_]*-[1-9]\d*(?:-R[1-9]\d*)?")
_SHA = re.compile(r"[0-9a-f]{40}")
_TEST_TAG = re.compile(r"@AC-\d+(?::[a-z0-9-]+)?")

#: Extensions that make a token in the agent's notes a file reference. A token needs one
#: of these to count, so "e.g." or "v1.2" is not a file, while ``factory.yaml`` is.
FILE_EXTENSIONS: frozenset[str] = frozenset(
    {
        "c", "cfg", "cjs", "cpp", "cs", "css", "csv", "go", "h", "hpp", "html", "ini",
        "java", "js", "json", "jsonl", "jsx", "kt", "lock", "mako", "md", "mjs", "php",
        "ps1", "py", "pyi", "rb", "rs", "sh", "sql", "toml", "ts", "tsx", "txt", "xml",
        "yaml", "yml",
    }
)  # fmt: skip

# A path ending in one of FILE_EXTENSIONS, not part of a URL or a longer token: it may not
# start after a word character, ".", "/", "\", ":" or "-", and may not run on into one.
_FILE_REF = re.compile(
    r"(?<![\w./\\:-])"
    r"((?:[\w.-]+[/\\])*[\w-][\w.-]*\.(?:"
    + "|".join(sorted(FILE_EXTENSIONS, key=lambda e: (-len(e), e)))
    + r"))"
    r"(?!\.?[\w/\\-])"
)
_TEST_REF = re.compile(r"(?<![\w@])" + _TEST_TAG.pattern + r"(?![\w:-])")


class SessionNameError(ValueError):
    """A session name is not ``<run>/<story>/<task>/<role>/<attempt>``."""


@dataclass(frozen=True)
class SessionName:
    """The parts of a session name."""

    run_id: uuid.UUID
    story_key: str
    #: ``None`` for a story-level session.
    task_key: str | None
    role: Role
    attempt: int

    def __str__(self) -> str:
        task = self.task_key or NO_TASK
        return f"{self.run_id}/{self.story_key}/{task}/{self.role.value}/{self.attempt}"


def session_name(
    run_id: uuid.UUID | str, story_key: str, task_key: str | None, role: Role | str, attempt: int
) -> str:
    """Format a session name; checked by :func:`parse_session`."""
    task = task_key or NO_TASK
    text = f"{run_id}/{story_key}/{task}/{Role(role).value}/{attempt}"
    return str(parse_session(text))


def parse_session(text: str) -> SessionName:
    """Read ``<run>/<story>/<task>/<role>/<attempt>``, or raise :class:`SessionNameError`."""
    parts = text.split("/")
    if len(parts) != 5:
        raise SessionNameError(f"session {text!r} must be <run>/<story>/<task>/<role>/<attempt>")
    run, story, task, role, attempt = parts
    try:
        run_id = uuid.UUID(run)
    except ValueError:
        raise SessionNameError(f"session {text!r}: run {run!r} is not a UUID") from None
    if str(run_id) != run:
        raise SessionNameError(f"session {text!r}: run must be written as {str(run_id)!r}")
    if not _JIRA_KEY.fullmatch(story):
        raise SessionNameError(f"session {text!r}: story {story!r} is not a Jira key")
    if task != NO_TASK and not _TASK_KEY.fullmatch(task):
        raise SessionNameError(f"session {text!r}: task {task!r} is not a Jira key or {NO_TASK!r}")
    try:
        role_value = Role(role)
    except ValueError:
        raise SessionNameError(f"session {text!r}: unknown role {role!r}") from None
    if not re.fullmatch(r"[1-9]\d*", attempt):
        raise SessionNameError(f"session {text!r}: attempt {attempt!r} is not 1, 2, 3, ...")
    return SessionName(
        run_id=run_id,
        story_key=story,
        task_key=None if task == NO_TASK else task,
        role=role_value,
        attempt=int(attempt),
    )


class _Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )


Result = Literal["pass", "fail"]


class TestResult(_Model):
    """One test tag and how it ran (the test runner's ``tests`` entries)."""

    __test__ = False  # not a pytest test class

    id: str
    result: Result

    @field_validator("id")
    @classmethod
    def _whole_tag(cls, value: str) -> str:
        if not _TEST_TAG.fullmatch(value):
            raise ValueError(f"{value!r} is not @AC-xxx or @AC-xxx:<slice>")
        return value


def _normalize_path(path: str) -> str:
    text = path.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


class Verified(_Model):
    """What the orchestrator saw in tool output. The agent never writes it."""

    #: The session's commit; ``None`` when it made none (research, plan, critique, failure).
    commit: str | None = None
    files_changed: tuple[str, ...] = Field(default=(), alias="filesChanged")
    tests: tuple[TestResult, ...] = ()
    checks: dict[str, Result] = Field(default_factory=dict)
    cost_usd: float = Field(default=0.0, alias="costUsd", ge=0, allow_inf_nan=False)

    @field_validator("commit")
    @classmethod
    def _sha(cls, value: str | None) -> str | None:
        if value is not None and not _SHA.fullmatch(value):
            raise ValueError(f"commit {value!r} is not a 40-character lower-case hex SHA")
        return value

    @field_validator("files_changed")
    @classmethod
    def _paths(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        out: list[str] = []
        for raw in value:
            path = _normalize_path(raw)
            parts = path.split("/")
            if not path or path.startswith("/") or re.match(r"[A-Za-z]:", path):
                raise ValueError(f"changed file {raw!r} must be a path relative to the repo")
            if any(p in ("", ".", "..") for p in parts):
                raise ValueError(f"changed file {raw!r} must not contain '', '.', or '..'")
            if path in out:
                raise ValueError(f"changed file {path!r} is listed twice")
            out.append(path)
        return tuple(out)

    @field_validator("tests")
    @classmethod
    def _unique_tests(cls, value: tuple[TestResult, ...]) -> tuple[TestResult, ...]:
        seen: set[str] = set()
        for test in value:
            if test.id in seen:
                raise ValueError(f"test {test.id!r} is listed twice")
            seen.add(test.id)
        return value

    @field_validator("checks")
    @classmethod
    def _check_names(cls, value: dict[str, Result]) -> dict[str, Result]:
        for name in value:
            if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
                raise ValueError(f"check name {name!r} must be lower-case letters, digits, _ -")
        return value


class AgentNotes(_Model):
    """What the agent wrote at the end of its session."""

    summary: str = ""
    decisions: tuple[str, ...] = ()
    interfaces: tuple[str, ...] = ()
    follow_ups: tuple[str, ...] = Field(default=(), alias="followUps")
    open_questions: tuple[str, ...] = Field(default=(), alias="openQuestions")

    def texts(self) -> list[tuple[str, str]]:
        """Every note as ``(field, text)``, with the wire field name."""
        out = [("summary", self.summary)]
        out += [("decisions", t) for t in self.decisions]
        out += [("interfaces", t) for t in self.interfaces]
        out += [("followUps", t) for t in self.follow_ups]
        out += [("openQuestions", t) for t in self.open_questions]
        return out


@dataclass(frozen=True)
class UnverifiedReference:
    """A file or test named in a note but absent from ``verified``."""

    kind: Literal["file", "test"]
    reference: str
    field: str

    def __str__(self) -> str:
        where = "filesChanged" if self.kind == "file" else "tests"
        return f"agentNotes.{self.field} names {self.kind} {self.reference!r}, not in {where}"


def _file_is_changed(reference: str, changed: tuple[str, ...]) -> bool:
    ref = _normalize_path(reference)
    return any(path == ref or path.endswith("/" + ref) for path in changed)


def _test_ran(reference: str, tests: tuple[TestResult, ...]) -> bool:
    return any(t.id == reference or t.id.startswith(reference + ":") for t in tests)


def unverified_references(notes: AgentNotes, verified: Verified) -> list[UnverifiedReference]:
    """Files and tests the notes name that ``verified`` does not show (§7.8).

    A file reference matches a changed file when it is the same path or a trailing part
    of it at a ``/`` (``store.py`` matches ``src/factory/records/store.py``). A test tag
    matches a test that ran when it is the same tag, or ``@AC-xxx`` covering a ran
    ``@AC-xxx:<slice>``.
    """
    found: list[UnverifiedReference] = []
    seen: set[tuple[str, str]] = set()
    for field, text in notes.texts():
        for match in _FILE_REF.finditer(text):
            ref = match.group(1)
            if not _file_is_changed(ref, verified.files_changed) and ("file", ref) not in seen:
                seen.add(("file", ref))
                found.append(UnverifiedReference("file", ref, field))
        for match in _TEST_REF.finditer(text):
            ref = match.group(0)
            if not _test_ran(ref, verified.tests) and ("test", ref) not in seen:
                seen.add(("test", ref))
                found.append(UnverifiedReference("test", ref, field))
    return found


class SessionRecord(_Model):
    """One session's handoff record (§7.8)."""

    session: str
    status: SessionStatus
    verified: Verified = Field(default_factory=Verified)
    agent_notes: AgentNotes = Field(default_factory=AgentNotes, alias="agentNotes")

    @field_validator("session")
    @classmethod
    def _session(cls, value: str) -> str:
        parse_session(value)  # raises SessionNameError, a ValueError
        return value

    @model_validator(mode="after")
    def _notes_match_verified(self, info: ValidationInfo) -> Self:
        if isinstance(info.context, dict) and info.context.get(_TRIMMED) is True:
            return self
        problems = unverified_references(self.agent_notes, self.verified)
        if problems:
            raise ValueError("; ".join(str(p) for p in problems))
        return self

    @property
    def name(self) -> SessionName:
        """The parsed ``session``."""
        return parse_session(self.session)

    def to_json(self) -> dict[str, Any]:
        """Plain JSON values with the brief's field names."""
        return self.model_dump(mode="json")

    def trimmed(self) -> SessionRecord:
        """This record cut to ``verified.commit``, ``verified.filesChanged``, and
        ``agentNotes.followUps`` (§7.8); every other field takes its default."""
        return trimmed_record(
            {
                "session": self.session,
                "status": self.status.value,
                "verified": {
                    "commit": self.verified.commit,
                    "filesChanged": list(self.verified.files_changed),
                },
                "agentNotes": {"followUps": list(self.agent_notes.follow_ups)},
            }
        )


#: The keys a trimmed record keeps, per part.
TRIMMED_KEYS: dict[str, frozenset[str]] = {
    "verified": frozenset({"commit", "filesChanged"}),
    "agentNotes": frozenset({"followUps"}),
}


def trimmed_record(data: dict[str, Any]) -> SessionRecord:
    """Validate a trimmed record: every check but the §7.8 reference check.

    Raises ``ValueError`` when a ``verified`` or ``agentNotes`` field that a trimmed
    record does not keep holds anything but its default, so a full record cannot skip the
    check this way.
    """
    record = SessionRecord.model_validate(data, context={_TRIMMED: True})
    for part, model, default in (
        ("verified", record.verified, Verified()),
        ("agentNotes", record.agent_notes, AgentNotes()),
    ):
        got, empty = model.model_dump(mode="json"), default.model_dump(mode="json")
        extra = sorted(k for k in got if k not in TRIMMED_KEYS[part] and got[k] != empty[k])
        if extra:
            raise ValueError(f"trimmed record {part} has fields it does not keep: {extra}")
    return record


__all__ = [
    "FILE_EXTENSIONS",
    "NO_TASK",
    "TRIMMED_KEYS",
    "AgentNotes",
    "SessionName",
    "SessionNameError",
    "SessionRecord",
    "TestResult",
    "UnverifiedReference",
    "Verified",
    "parse_session",
    "session_name",
    "trimmed_record",
    "unverified_references",
]
