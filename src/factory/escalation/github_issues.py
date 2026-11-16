"""GitHub issues for escalations, plan approvals, and the go or no-go (brief §7.10, §7.13).

Three issue flows share one shape (decision 0050):

- :func:`create_escalation_issue` for a stop: label ``factory-escalation``, assigned to
  ``escalation.owner``, with the stop code, run, story, and task, what was tried, the raw
  error, the source documents, the question, the options, the blocked work, and the
  AI-labeled diagnosis from :func:`~factory.escalation.diagnosis.run_diagnosis`.
- :func:`create_plan_approval_issue` for a high-risk plan (§7.15): label
  ``factory-plan-approval``, assigned to the owner, with the plan summary, files, cited
  IDs, and the critic's findings.
- :func:`create_release_issue` for the production go or no-go: label
  ``factory-release``, assigned to ``escalation.release_approver``.

With ``github.dry_run: true`` each issue is a JSON file under
``<workspace_root>/runs/<run-id>/github/`` (``issues/``, ``plan-approvals/``,
``releases/``), named by the issue's stable ID. A file that already exists is returned
as is and never rewritten, so a rerun writes nothing and an answer already written into
the file (E2-S4-T3) is kept. Live mode is E2-S4-T2; here it raises
``NotImplementedError``.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from factory.config import FactoryConfig
from factory.db.models import StopCode
from factory.escalation.diagnosis import LABEL as DIAGNOSIS_LABEL
from factory.escalation.stop_codes import EscalationRequest
from factory.rpi.schemas import CritiqueVerdict, ImplementationPlan

#: Issue labels (brief §7.10).
ESCALATION_LABEL = "factory-escalation"
PLAN_APPROVAL_LABEL = "factory-plan-approval"
RELEASE_LABEL = "factory-release"

#: Folders under ``runs/<run-id>/github/`` in dry-run mode, one per flow.
ISSUES_DIR = "issues"
PLAN_APPROVALS_DIR = "plan-approvals"
RELEASES_DIR = "releases"

#: Version of the dry-run file layout.
FILE_FORMAT = 1

IssueKind = Literal["escalation", "plan_approval", "release"]

#: The question an escalation asks when no agent asked one (decision 0050 item 4).
DEFAULT_QUESTION = "How should the factory continue with this task?"

_LIVE_MODE = "live GitHub issues are not built yet (E2-S4-T2); set github.dry_run: true"


class _Spec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


def _safe_segment(value: str, what: str) -> str:
    """Reject an ID that cannot be a file name inside its folder."""
    if (
        not value
        or value != value.strip()
        or value in {".", ".."}
        or any(c in value for c in "/\\\0:")
    ):
        raise ValueError(f"{what} is not a safe file name: {value!r}")
    return value


def _clean(items: Iterable[str], what: str) -> list[str]:
    """Strip, drop duplicates in order, and refuse blanks."""
    out: list[str] = []
    for item in items:
        text = item.strip()
        if not text:
            raise ValueError(f"{what} may not hold a blank entry")
        if text not in out:
            out.append(text)
    return out


class IssueSpec(_Spec):
    """What an escalation issue holds (brief §7.10 step 3).

    ``escalation_id`` is the ``escalations`` row's ID (stable across reruns) and names the
    dry-run file. ``diagnosis`` is the text :func:`run_diagnosis` returns; it must start
    with its ``AI-written diagnosis:`` label.
    """

    escalation_id: str
    stop_code: StopCode
    run_id: str
    story_id: str
    task_id: str | None
    step: str = ""
    detector: str = ""
    what_was_tried: list[str] = Field(default_factory=list)
    raw_error: str = Field(min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)
    source_docs: list[str] = Field(default_factory=list)
    question: str = Field(min_length=1)
    options: list[str] = Field(default_factory=list)
    blocked_work: list[str] = Field(default_factory=list)
    diagnosis: str

    @field_validator("escalation_id")
    @classmethod
    def _uuid(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("run_id", "story_id", "task_id")
    @classmethod
    def _segment(cls, value: str | None) -> str | None:
        return None if value is None else _safe_segment(value, "ID")

    @field_validator("what_was_tried", "source_docs", "options", "blocked_work")
    @classmethod
    def _lists(cls, value: list[str]) -> list[str]:
        return _clean(value, "a list")

    @field_validator("question", "raw_error")
    @classmethod
    def _text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("may not be blank")
        return value.strip()

    @field_validator("diagnosis")
    @classmethod
    def _labeled(cls, value: str) -> str:
        if not value.startswith(DIAGNOSIS_LABEL):
            raise ValueError(f"the diagnosis must start with {DIAGNOSIS_LABEL!r}")
        return value.strip()

    @classmethod
    def from_escalation(
        cls,
        request: EscalationRequest,
        *,
        diagnosis: str,
        what_was_tried: Sequence[str] = (),
        source_docs: Sequence[str] | None = None,
        blocked_work: Sequence[str] = (),
    ) -> IssueSpec:
        """The issue for an ``escalate`` node's request (decision 0050 item 4).

        The raw error is the request's reason. A question-caused stop asks the agent's
        question (its reason) with its options and cited IDs; any other stop asks
        :data:`DEFAULT_QUESTION`. ``source_docs`` defaults to the IDs in ``details``.
        """
        details = dict(request.details)
        asked = request.question_id is not None
        ids = details.get("ids") if source_docs is None else list(source_docs)
        options = details.get("options") if asked else None
        return cls(
            escalation_id=request.escalation_id,
            stop_code=request.code,
            run_id=request.run_id,
            story_id=request.story_key,
            task_id=request.task_key,
            step=request.step,
            detector=request.detector,
            what_was_tried=list(what_was_tried),
            raw_error=request.reason,
            details=details,
            source_docs=[str(i) for i in ids] if isinstance(ids, list) else [],
            question=request.reason if asked else DEFAULT_QUESTION,
            options=[str(o) for o in options] if isinstance(options, list) else [],
            blocked_work=list(blocked_work),
            diagnosis=diagnosis,
        )

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class CriticFinding(_Spec):
    """One critic finding as the approval issue shows it."""

    cites: str = Field(min_length=1)
    text: str = Field(min_length=1)


class PlanApprovalSpec(_Spec):
    """What a high-risk plan's approval issue holds (brief §7.15).

    One issue per task and plan round, matching ``PlanApprovalLookup(task_key, round)``.
    """

    run_id: str
    story_id: str
    task_id: str
    plan_round: int = Field(ge=1)
    plan_summary: list[str] = Field(min_length=1)
    files: list[str] = Field(min_length=1)
    cited_ids: list[str] = Field(min_length=1)
    critic_verdict: Literal["pass", "revise", "block"]
    critic_findings: list[CriticFinding] = Field(default_factory=list)

    @field_validator("run_id", "story_id", "task_id")
    @classmethod
    def _segment(cls, value: str) -> str:
        return _safe_segment(value, "ID")

    @field_validator("plan_summary", "files", "cited_ids")
    @classmethod
    def _lists(cls, value: list[str]) -> list[str]:
        return _clean(value, "a list")

    @property
    def approval_id(self) -> str:
        """The stable ID that names the issue: ``<task>.plan-<round>``."""
        return f"{self.task_id}.plan-{self.plan_round}"

    @classmethod
    def from_plan(
        cls,
        *,
        run_id: str,
        story_id: str,
        task_id: str,
        plan_round: int,
        plan: ImplementationPlan,
        verdict: CritiqueVerdict,
    ) -> PlanApprovalSpec:
        """The approval issue for a plan and the critic's verdict on it."""
        return cls(
            run_id=run_id,
            story_id=story_id,
            task_id=task_id,
            plan_round=plan_round,
            plan_summary=[step.description for step in plan.steps],
            files=list(plan.files),
            cited_ids=[i for step in plan.steps for i in step.cited_ids],  # deduped by _clean
            critic_verdict=verdict.verdict,
            critic_findings=[CriticFinding(cites=f.cites, text=f.text) for f in verdict.findings],
        )

    def to_json(self) -> dict[str, Any]:
        return {**self.model_dump(mode="json"), "approval_id": self.approval_id}


class ReleaseSpec(_Spec):
    """What the production go or no-go issue holds (brief §7.10, §7.12).

    ``release_id`` names the issue; one run may ask more than once (after a no-go).
    ``summary`` is optional and, like every AI-written summary, must carry its label.
    """

    release_id: str
    run_id: str
    commit_sha: str = Field(min_length=1)
    image_digest: str = Field(min_length=1)
    evidence_path: str = Field(min_length=1)
    staging_result: str = Field(min_length=1)
    open_escalations: list[str] = Field(default_factory=list)
    summary: str | None = None

    @field_validator("release_id", "run_id")
    @classmethod
    def _segment(cls, value: str) -> str:
        return _safe_segment(value, "ID")

    @field_validator("open_escalations")
    @classmethod
    def _lists(cls, value: list[str]) -> list[str]:
        return _clean(value, "a list")

    @field_validator("summary")
    @classmethod
    def _labeled(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("AI-written"):
            raise ValueError("an AI-written summary must start with 'AI-written'")
        return value

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


# --- paths ----------------------------------------------------------------------------


def github_dir(config: FactoryConfig, run_id: str) -> Path:
    """``<workspace_root>/runs/<run-id>/github/`` (brief §7.13)."""
    return config.runs_dir(run_id) / "github"


def escalation_issue_path(config: FactoryConfig, run_id: str, escalation_id: str) -> Path:
    """Where the dry-run file of an escalation issue lives."""
    name = str(uuid.UUID(escalation_id))
    return github_dir(config, run_id) / ISSUES_DIR / f"{name}.json"


def plan_approval_issue_path(config: FactoryConfig, run_id: str, approval_id: str) -> Path:
    """Where the dry-run file of a plan approval issue lives."""
    name = _safe_segment(approval_id, "approval ID")
    return github_dir(config, run_id) / PLAN_APPROVALS_DIR / f"{name}.json"


def release_issue_path(config: FactoryConfig, run_id: str, release_id: str) -> Path:
    """Where the dry-run file of a go or no-go issue lives."""
    name = _safe_segment(release_id, "release ID")
    return github_dir(config, run_id) / RELEASES_DIR / f"{name}.json"


# --- titles and bodies ----------------------------------------------------------------


def _where(story_id: str, task_id: str | None) -> str:
    return f"{story_id}/{task_id}" if task_id else story_id


def escalation_title(spec: IssueSpec) -> str:
    """Unique per escalation, so live mode can find an open issue by title (E2-S4-T2)."""
    where = _where(spec.story_id, spec.task_id)
    return f"[{spec.stop_code.value}] {where}: escalation {spec.escalation_id}"


def plan_approval_title(spec: PlanApprovalSpec) -> str:
    return f"[plan approval] {spec.story_id}/{spec.task_id}: plan round {spec.plan_round}"


def release_title(spec: ReleaseSpec) -> str:
    return f"[go or no-go] run {spec.run_id}: release {spec.release_id}"


def _fence(text: str) -> str:
    """A code block that the text cannot close early."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}\n{text}\n{ticks}"


def _bullets(items: Sequence[str], empty: str = "none") -> str:
    return "\n".join(f"- {item}" for item in items) if items else f"- {empty}"


def escalation_body(spec: IssueSpec, owner: str) -> str:
    details = json.dumps(spec.details, indent=2, ensure_ascii=False, sort_keys=True)
    lines = [
        f"**Stop code:** `{spec.stop_code.value}`",
        f"**Run:** `{spec.run_id}`",
        f"**Story:** `{spec.story_id}`",
        f"**Task:** `{spec.task_id or '-'}`",
        f"**Step:** `{spec.step or '-'}` · **Detected by:** `{spec.detector or '-'}`",
        f"**Escalation ID:** `{spec.escalation_id}`",
        "",
        "## What was tried",
        _bullets(spec.what_was_tried, "nothing recorded"),
        "",
        "## Raw error",
        _fence(spec.raw_error),
        "",
        "Details:",
        _fence(details),
        "",
        "## Source documents",
        _bullets(spec.source_docs),
        "",
        "## Question",
        spec.question,
        "",
        "## Options",
        _bullets(spec.options, "none offered"),
        "",
        "## Blocked work",
        _bullets(spec.blocked_work),
        "",
        "## Diagnosis",
        spec.diagnosis,
        "",
        "## How to answer",
        f"Comment `Answer: <your answer>` as {owner}, then close this issue."
        " Other comments are ignored.",
    ]
    return "\n".join(lines) + "\n"


def plan_approval_body(spec: PlanApprovalSpec, owner: str) -> str:
    findings = [f"{f.cites}: {f.text}" for f in spec.critic_findings]
    lines = [
        f"**Run:** `{spec.run_id}`",
        f"**Story:** `{spec.story_id}`",
        f"**Task:** `{spec.task_id}` (high risk)",
        f"**Plan round:** {spec.plan_round}",
        "",
        "## Plan summary",
        "\n".join(f"{n}. {step}" for n, step in enumerate(spec.plan_summary, start=1)),
        "",
        "## Files",
        _bullets([f"`{f}`" for f in spec.files]),
        "",
        "## Cited IDs",
        _bullets(spec.cited_ids),
        "",
        f"## Critic findings (verdict: `{spec.critic_verdict}`)",
        _bullets(findings),
        "",
        "## How to answer",
        f"Comment as {owner} with exactly one of `pass`, `revise: <feedback>`, or"
        " `block: <reason>`.",
    ]
    return "\n".join(lines) + "\n"


def release_body(spec: ReleaseSpec, approver: str) -> str:
    lines = [
        f"**Run:** `{spec.run_id}`",
        f"**Release:** `{spec.release_id}`",
        f"**Commit:** `{spec.commit_sha}`",
        f"**Image digest:** `{spec.image_digest}`",
        f"**Evidence pack:** `{spec.evidence_path}`",
        "",
        "## Staging result",
        spec.staging_result,
        "",
        "## Open escalations",
        _bullets(spec.open_escalations),
    ]
    if spec.summary:
        lines += ["", "## Summary", spec.summary]
    lines += [
        "",
        "## How to answer",
        f"Comment as {approver} with `go` or `no-go: <reason>`.",
    ]
    return "\n".join(lines) + "\n"


# --- writing --------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _issue_file(
    *,
    kind: IssueKind,
    issue_id: str,
    title: str,
    body: str,
    label: str,
    assignee: str,
    spec: Mapping[str, Any],
    created_at: datetime,
) -> dict[str, Any]:
    return {
        "format": FILE_FORMAT,
        "kind": kind,
        "id": issue_id,
        "title": title,
        "body": body,
        "labels": [label],
        "assignees": [assignee],
        "state": "open",
        "created_at": created_at.astimezone(UTC).isoformat(),
        "spec": dict(spec),
        "comments": [],
        "answer": None,
    }


def _write_once(path: Path, data: Mapping[str, Any]) -> Path:
    """Write ``data`` to ``path`` unless the file exists; return ``path`` either way."""
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)
    return path


def create_escalation_issue(
    spec: IssueSpec, config: FactoryConfig, *, now: datetime | None = None
) -> Path:
    """Open the escalation issue; in dry-run mode, write its file and return the path.

    Calling it again for the same ``escalation_id`` writes nothing and returns the same
    path.
    """
    if not config.github.dry_run:
        raise NotImplementedError(_LIVE_MODE)
    owner = config.escalation.owner
    path = escalation_issue_path(config, spec.run_id, spec.escalation_id)
    return _write_once(
        path,
        _issue_file(
            kind="escalation",
            issue_id=spec.escalation_id,
            title=escalation_title(spec),
            body=escalation_body(spec, owner),
            label=ESCALATION_LABEL,
            assignee=owner,
            spec=spec.to_json(),
            created_at=now or _now(),
        ),
    )


def create_plan_approval_issue(
    spec: PlanApprovalSpec, config: FactoryConfig, *, now: datetime | None = None
) -> Path:
    """Open a high-risk plan's approval issue; one per task and plan round."""
    if not config.github.dry_run:
        raise NotImplementedError(_LIVE_MODE)
    owner = config.escalation.owner
    path = plan_approval_issue_path(config, spec.run_id, spec.approval_id)
    return _write_once(
        path,
        _issue_file(
            kind="plan_approval",
            issue_id=spec.approval_id,
            title=plan_approval_title(spec),
            body=plan_approval_body(spec, owner),
            label=PLAN_APPROVAL_LABEL,
            assignee=owner,
            spec=spec.to_json(),
            created_at=now or _now(),
        ),
    )


def create_release_issue(
    spec: ReleaseSpec, config: FactoryConfig, *, now: datetime | None = None
) -> Path:
    """Open the production go or no-go issue, assigned to the release approver."""
    if not config.github.dry_run:
        raise NotImplementedError(_LIVE_MODE)
    approver = config.escalation.release_approver
    path = release_issue_path(config, spec.run_id, spec.release_id)
    return _write_once(
        path,
        _issue_file(
            kind="release",
            issue_id=spec.release_id,
            title=release_title(spec),
            body=release_body(spec, approver),
            label=RELEASE_LABEL,
            assignee=approver,
            spec=spec.to_json(),
            created_at=now or _now(),
        ),
    )


__all__ = [
    "DEFAULT_QUESTION",
    "ESCALATION_LABEL",
    "FILE_FORMAT",
    "ISSUES_DIR",
    "PLAN_APPROVALS_DIR",
    "PLAN_APPROVAL_LABEL",
    "RELEASES_DIR",
    "RELEASE_LABEL",
    "CriticFinding",
    "IssueKind",
    "IssueSpec",
    "PlanApprovalSpec",
    "ReleaseSpec",
    "create_escalation_issue",
    "create_plan_approval_issue",
    "create_release_issue",
    "escalation_body",
    "escalation_issue_path",
    "escalation_title",
    "github_dir",
    "plan_approval_body",
    "plan_approval_issue_path",
    "plan_approval_title",
    "release_body",
    "release_issue_path",
    "release_title",
]
