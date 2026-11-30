"""Stage 8's evidence summary session (decision 0091; the seam is decision 0090's).

:class:`SessionSummarizer` is a :data:`~factory.release.evidence.Summarizer`: given the
evidence pack's facts, it runs one session of role ``release_summarizer`` and returns the
summary's text. :func:`~factory.release.evidence.summarize_evidence` adds the label
``AI-written summary (not evidence):``; the model never writes it.

The owner's choice (decision 0091):

- **Role and tier:** ``release_summarizer``, ``models.roles`` (``cheap`` in the shipped
  configs).
- **Read only.** The only tool is the SDK's ``read_file`` (:func:`summary_tools`), and the
  guard policy has nothing editable (:func:`summary_policy`). The bundle is a digest of
  the facts (:func:`summary_facts`, decision 0141):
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
#: Questions, answers, and decision titles longer than this are cut in the bundle.
TEXT_CHARS: Final = 300
CUT_MARK: Final = " [cut]"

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


def _cut(text: Any, limit: int = TEXT_CHARS) -> Any:
    """``text`` cut to ``limit`` characters with a marker; non-strings unchanged."""
    if isinstance(text, str) and len(text) > limit:
        return text[:limit].rstrip() + CUT_MARK
    return text


def _staging_digest(staging: Mapping[str, Any]) -> dict[str, Any]:
    current = staging.get("current") or {}
    failed = [
        s.get("name")
        for s in current.get("steps") or []
        if isinstance(s, Mapping) and s.get("result") not in ("pass", None)
    ]
    return {
        "current": {
            "deploy": current.get("deploy"),
            "status": current.get("status"),
            "commit": current.get("commit"),
            "steps_not_passing": failed,
        },
        "deploys": [
            {k: d.get(k) for k in ("deploy", "status", "commit", "failed_step", "failed_check")}
            for d in staging.get("deploys") or []
            if isinstance(d, Mapping)
        ],
    }


def _scenarios_digest(scenarios: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in scenarios.items() if k != "scenarios"}
    out["scenarios"] = [
        {"hs_id": s.get("hs_id"), "passed": s.get("passed")}
        for s in scenarios.get("scenarios") or []
        if isinstance(s, Mapping)
    ]
    return out


def _story_digest(story: Mapping[str, Any]) -> dict[str, Any]:
    tests = story.get("tests") or {}
    trace = story.get("traceability") or {}
    return {
        "key": story.get("key"),
        "summary": story.get("summary"),
        "merged": bool(story.get("merge_commit")),
        "merge_commit": story.get("merge_commit"),
        "review_round": story.get("review_round"),
        "gate_ok": story.get("gate_ok"),
        "tests_passing": sum(1 for r in tests.values() if r == "pass"),
        "tests_not_passing": sorted(t for t, r in tests.items() if r != "pass"),
        "traceability": {
            "ok": trace.get("ok"),
            "passing_acs": len(trace.get("passing_acs") or []),
            "missing_acs": list(trace.get("missing_acs") or []),
            "not_passing_acs": list(trace.get("not_passing_acs") or []),
            "unlinked_commits": len(trace.get("unlinked_commits") or []),
        },
    }


def _traceability_digest(table: list[Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for row in table:
        if not isinstance(row, Mapping):
            continue
        result = str(row.get("result"))
        counts[result] = counts.get(result, 0) + 1
        failed_hs = [
            h.get("hs_id")
            for h in row.get("hidden_scenarios") or []
            if isinstance(h, Mapping) and h.get("passed") is False
        ]
        if result != "pass" or failed_hs:
            rows.append(
                {
                    "requirement": row.get("requirement"),
                    "ac": row.get("ac"),
                    "result": result,
                    "stories": list(row.get("stories") or []),
                    "failed_hidden_scenarios": failed_hs,
                }
            )
    return {"rows": sum(counts.values()), "by_result": counts, "not_passing": rows}


def summary_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The digest of the evidence facts that the summary session reads.

    The full facts outgrew the session's context in run 8 (a 148 KB bundle, three
    context stops). The digest keeps every verdict and everything that is not passing,
    and drops what the summary does not need: commit lists, file hashes, test log paths,
    issue paths, and long question and answer text (cut to :data:`TEXT_CHARS`). A decision
    whose escalation is listed is left out, since the escalation carries its answer. Keys
    the digest does not know are passed through unchanged. The evidence pack itself is
    unchanged.
    """
    out: dict[str, Any] = {}
    escalation_ids: set[str] = set()
    for key, value in facts.items():
        if key == "staging" and isinstance(value, Mapping):
            out[key] = _staging_digest(value)
        elif key == "hidden_scenarios" and isinstance(value, Mapping):
            out[key] = _scenarios_digest(value)
        elif key == "stories" and isinstance(value, list):
            out[key] = [_story_digest(s) for s in value if isinstance(s, Mapping)]
        elif key == "traceability" and isinstance(value, list):
            out[key] = _traceability_digest(value)
        elif key == "escalations" and isinstance(value, list):
            items = [e for e in value if isinstance(e, Mapping)]
            escalation_ids = {str(e.get("id")) for e in items}
            out[key] = [
                {
                    "id": e.get("id"),
                    "kind": e.get("kind"),
                    "stop_code": e.get("stop_code"),
                    "status": e.get("status"),
                    "story": e.get("story"),
                    "task": e.get("task"),
                    "ids": list(e.get("ids") or []),
                    "question": _cut(e.get("question")),
                    "answer": _cut(e.get("answer")),
                }
                for e in items
            ]
        elif key == "files" and isinstance(value, list):
            out[key] = {"count": len(value)}
        elif key == "test_logs" and isinstance(value, list):
            out[key] = {
                "count": len(value),
                "missing": sum(
                    1 for t in value if isinstance(t, Mapping) and t.get("found") is False
                ),
            }
        elif key != "decisions":
            out[key] = value
    decisions = facts.get("decisions")
    if isinstance(decisions, list):
        out["decisions"] = [
            {"title": _cut(d.get("title")), "answer": _cut(d.get("answer"))}
            for d in decisions
            if isinstance(d, Mapping) and str(d.get("escalation_id")) not in escalation_ids
        ]
    return out


def summary_bundle(
    facts: Mapping[str, Any], *, run_id: str, attempt: int, problems: list[str]
) -> dict[str, Any]:
    """What the session reads: the facts' digest, and why the last try was refused."""
    return {
        "role": ROLE.value,
        "run_id": run_id,
        "attempt": attempt,
        "max_chars": MAX_SUMMARY_CHARS,
        "previous_problems": list(problems),
        "facts": summary_facts(facts),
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
    "summary_facts",
    "summary_policy",
    "summary_tools",
]
