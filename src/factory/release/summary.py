"""Stage 8's evidence summary session (decision 0091; the seam is decision 0090's).

:class:`SessionSummarizer` is a :data:`~factory.release.evidence.Summarizer`: given the
evidence pack's facts, it runs one session of role ``release_summarizer`` and returns the
summary's text. :func:`~factory.release.evidence.summarize_evidence` adds the label
``AI-written summary (not evidence):``; the model never writes it.

The owner's choice (decision 0091):

- **Role and tier:** ``release_summarizer``, ``models.roles`` (``cheap`` in the shipped
  configs).
- **Read only.** The only tool is the SDK's ``read_file`` (:func:`summary_tools`), and the
  guard policy has nothing editable (:func:`summary_policy`). The bundle is the facts:
  ``runs/<run>/release/summary/bundle-<n>.json``.
- **Cost:** a run-level session, ``costs.session`` =
  :func:`~factory.checks.limits.run_session_name` (``<run>/-/-/release_summarizer/<n>``),
  under the run budget like every session. The runner's task ID is :data:`SUMMARY_TASK`.
- **One summary per evidence pack.** ``build_evidence`` calls the summarizer only when the
  facts changed. A session that fails (not ``done``, or output not a
  :class:`ReleaseSummary`) is tried again, up to ``limits.attempts_per_check`` sessions
  per call; then :class:`SummaryError` is raised and the pack says the summary is not
  available. A guard block ends the call at once (:data:`BLOCKED_EVENT`).

Every session leaves ``session-<n>.json`` (bundle, result, problems) next to its bundle.
No handoff record is saved, as for other run-level sessions (decision 0038).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import policy_for_role
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.checks.limits import CostEntry, CostSink, run_session_name
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus
from factory.escalation.stop_codes import from_guard_blocks
from factory.observability.events import EventSink

if TYPE_CHECKING:
    from openhands.sdk import Tool

ROLE: Final = Role.RELEASE_SUMMARIZER
#: The runner's ``task_id`` for the summary session (it belongs to no Jira task).
SUMMARY_TASK: Final = "RELEASE"
SUMMARY_TOOL_NAMES: Final = ("read_file",)
MAX_SUMMARY_CHARS: Final = 1500
#: The label the factory adds; a summary that writes it itself is refused.
_LABEL_START: Final = "AI-written"

SESSION_FAILED_EVENT: Final = "release_summary_failed"
BLOCKED_EVENT: Final = "release_summary_blocked"


class SummaryError(Exception):
    """No summary: every session failed, or a guard blocked one. ``problems`` says why."""

    def __init__(self, message: str, problems: list[str]) -> None:
        self.problems = problems
        super().__init__(message)


class ReleaseSummary(BaseModel):
    """The session's ``finish`` output."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=MAX_SUMMARY_CHARS)


def summary_dir(config: FactoryConfig, run_id: str) -> Path:
    """``runs/<run>/release/summary/``: bundles and session files."""
    return config.runs_dir(run_id) / "release" / "summary"


def summary_tools() -> list[Tool]:
    """The session's tool specs: the SDK's ``read_file`` only."""
    from openhands.sdk import Tool
    from openhands.tools.gemini import ReadFileTool

    if ReadFileTool.name not in SUMMARY_TOOL_NAMES:
        raise ValueError(f"summary tool {ReadFileTool.name!r} is not read_file")
    return [Tool(name=ReadFileTool.name)]


def summary_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a summary session: nothing is editable."""
    policy = policy_for_role(config, ROLE)
    if policy.editable:
        raise ValueError(f"summary policy allows edits: {list(policy.editable)}")
    return policy


def summary_bundle(
    facts: Mapping[str, Any], *, run_id: str, attempt: int, problems: list[str]
) -> dict[str, Any]:
    """What the session reads: the evidence facts, and why the last try was refused."""
    return {
        "role": ROLE.value,
        "run_id": run_id,
        "attempt": attempt,
        "max_chars": MAX_SUMMARY_CHARS,
        "previous_problems": list(problems),
        "facts": dict(facts),
    }


def check_summary(result: SessionResult) -> tuple[str | None, list[str]]:
    """The summary's text and ``[]``, or ``None`` and the problems."""
    if result.status != SessionStatus.DONE:
        return None, [f"the session ended {result.status.value}, not done"]
    try:
        output = ReleaseSummary.model_validate(result.structured_output)
    except ValidationError as exc:
        return None, [f"output: {err['msg']} at {list(err['loc'])}" for err in exc.errors()]
    text = output.summary.strip()
    if not text:
        return None, ["output: the summary is blank"]
    if text.startswith(_LABEL_START):
        return None, ["output: do not write the AI-written label; the factory adds it"]
    return text, []


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))


class SessionSummarizer:
    """A :data:`~factory.release.evidence.Summarizer` backed by model sessions."""

    def __init__(
        self,
        config: FactoryConfig,
        run_id: str,
        runner: AgentRunner,
        *,
        on_cost: CostSink | None = None,
        on_event: EventSink | None = None,
    ) -> None:
        self.config = config
        self.run_id = str(uuid.UUID(run_id))
        self.runner = runner
        self.on_cost = on_cost
        self.on_event = on_event
        self.sessions: list[int] = []

    def _emit(self, kind: str, message: str, data: dict[str, Any]) -> None:
        if self.on_event is not None:
            self.on_event(kind, message, data)

    def __call__(self, facts: Mapping[str, Any]) -> str:
        work = summary_dir(self.config, self.run_id)
        model = ModelSpec.for_role(self.config, ROLE)
        number = len(list(work.glob("session-*.json")))
        problems: list[str] = []
        for _ in range(self.config.limits.attempts_per_check):
            number += 1
            bundle = work / f"bundle-{number}.json"
            _write_json(
                bundle,
                summary_bundle(facts, run_id=self.run_id, attempt=number, problems=problems),
            )
            result = self.runner.run_session(ROLE, bundle, SUMMARY_TASK, model, ReleaseSummary)
            self.sessions.append(number)
            if self.on_cost is not None:
                name = run_session_name(uuid.UUID(self.run_id), ROLE, number)
                self.on_cost(CostEntry.from_result(name, None, None, ROLE, model.tier, result))
            stop = from_guard_blocks(result.guard_blocks)
            text: str | None = None
            if stop is not None:
                problems = [stop.reason]
            else:
                text, problems = check_summary(result)
            _write_json(
                work / f"session-{number}.json",
                {
                    "session": number,
                    "tier": model.tier,
                    "bundle": str(bundle),
                    "result": result.model_dump(mode="json"),
                    "problems": problems,
                },
            )
            if stop is not None:
                self._emit(
                    BLOCKED_EVENT,
                    f"release summary session {number} was blocked ({stop.code.value})",
                    {"session": number, "stop_code": stop.code.value},
                )
                raise SummaryError("a guard blocked the release summary session", problems)
            if text is not None:
                return text
            self._emit(
                SESSION_FAILED_EVENT,
                f"release summary session {number} failed its check",
                {"session": number, "problems": problems},
            )
        raise SummaryError(
            f"the release summary failed {self.config.limits.attempts_per_check} time(s)",
            problems,
        )


__all__ = [
    "BLOCKED_EVENT",
    "MAX_SUMMARY_CHARS",
    "ROLE",
    "SESSION_FAILED_EVENT",
    "SUMMARY_TASK",
    "SUMMARY_TOOL_NAMES",
    "ReleaseSummary",
    "SessionSummarizer",
    "SummaryError",
    "check_summary",
    "summary_bundle",
    "summary_dir",
    "summary_policy",
    "summary_tools",
]
