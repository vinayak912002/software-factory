"""Stage 8's production go or no-go (brief §7.10; decision 0091).

The gate has three parts:

1. :func:`create_release_gate` opens round ``n``'s ``factory-release`` issue
   (``release-<n>``) for an evidence pack, assigned to ``escalation.release_approver``.
   The issue holds the pack's commit, image digest, staging result, verdicts, open
   escalations, the labeled AI-written summary, and the path of ``evidence.md`` in the
   app repository. The round is also an ``escalations`` row (kind ``release``, no stop
   code, ID :func:`release_escalation_id`), and the release approver is notified once
   (``github/notifications/release-<n>.json``). In dry-run mode the issue is
   ``runs/<run>/github/releases/release-<n>.json``. Repeat-safe: a round for the same
   pack (its ``facts_hash``) is reused.
2. :func:`check_release` looks at the issue once, through
   :func:`~factory.escalation.poll.check_issue`: only ``go`` or ``no-go: <reason>`` from
   the release approver, followed by the issue being closed, is an answer. Every other
   comment is ignored (``answer_ignored``). The answer is recorded once by
   :func:`record_release_answer`.
3. :class:`EvidenceGateNode` (:func:`make_evidence_gate_node`) is the ``evidence_gate``
   stage: evidence pack, then round, then answer. It routes the run.

What an answer does (the owner's choice, decision 0091):

- ``go``: the run goes on to the ``production`` stage. :class:`ReleaseDecision` carries the
  pack's commit and image digest, which production deploys (never the app clone's
  ``HEAD``).
- ``no-go: <reason>`` naming one or more of the run's Jira story keys: those stories are
  set to ``needs_rebuild`` and listed in ``RunState.reopened``, so the run goes back to
  ``build``. Other keys in the reason with the same project prefix (a task key, a story
  not in the run) are listed as ``ignored_keys``. A named story that is ``escalated``
  waits for its own answer and is ``skipped``.
- ``no-go: <reason>`` that reopens no story ends the run: ``runs.status`` ``stopped``.

Either way the answer is written to ``decisions`` (one row per round, by the round's
escalation ID), to ``docs/decisions/<escalation-id>.md`` in the app clone (committed
alone on ``app_default_branch``, not pushed), and to the round's outcome file
``runs/<run>/release/release-<n>.json``. The escalation row is resolved.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from github.Repository import Repository
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from factory.config import FactoryConfig
from factory.db.models import (
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    Run,
    RunStatus,
    StoryStatus,
)
from factory.db.models import Story as StoryRow
from factory.escalation.github_issues import (
    RELEASES_DIR,
    ReleaseSpec,
    create_release_issue,
    github_dir,
    release_issue_path,
)
from factory.escalation.notify import notify_owner
from factory.escalation.poll import Answer, check_issue, notify_once
from factory.escalation.stop_codes import ESCALATION_NAMESPACE
from factory.graph.worktree import WorkspaceError, commit_paths
from factory.observability.events import EventSink
from factory.release.evidence import (
    EVIDENCE_FORMAT,
    MARKDOWN_FILE,
    SUMMARY_LABEL,
    Summarizer,
    app_evidence_relpath,
    build_evidence,
)

if TYPE_CHECKING:
    from factory.graph.nodes import Node, StageUpdate
    from factory.graph.state import EscalationRef, RunState, StoryState

GATE_FORMAT: Final = "factory-release-gate/1"
RELEASE_PREFIX: Final = "release-"

RELEASE_ISSUE_EVENT: Final = "release_issue"
RELEASE_NOTIFIED_EVENT: Final = "release_notified"
RELEASE_GO_EVENT: Final = "release_go"
RELEASE_NO_GO_EVENT: Final = "release_no_go"
STORY_REOPENED_EVENT: Final = "story_reopened"

Outcome = Literal["go", "reopen", "end"]
_KEY = re.compile(r"\b([A-Z][A-Z0-9_]*)-([0-9]+)\b")
_RELEASE_FILE = re.compile(rf"^{RELEASE_PREFIX}([1-9][0-9]*)\.json$")


class ReleaseGateError(Exception):
    """The gate cannot open a round or record an answer."""


def _no_event(_kind: str, _message: str, _data: dict[str, Any]) -> None:
    return None


# --- paths and IDs -----------------------------------------------------------------------


def release_dir(config: FactoryConfig, run_id: str) -> Path:
    """``runs/<run>/release/``: round outcomes (and the summary sessions' folder)."""
    return config.runs_dir(run_id) / "release"


def release_id_for(round_number: int) -> str:
    if round_number < 1:
        raise ValueError(f"release round must be >= 1, not {round_number}")
    return f"{RELEASE_PREFIX}{round_number}"


def decision_path(config: FactoryConfig, run_id: str, release_id: str) -> Path:
    """The round's outcome file, written once the answer is recorded."""
    return release_dir(config, run_id) / f"{release_id}.json"


def release_notification_path(config: FactoryConfig, run_id: str, release_id: str) -> Path:
    return github_dir(config, run_id) / "notifications" / f"{release_id}.json"


def release_escalation_id(run_id: str, release_id: str) -> uuid.UUID:
    """The ``escalations.id`` of round ``release_id`` (stable, so a rerun adds no row)."""
    return uuid.uuid5(ESCALATION_NAMESPACE, f"{run_id}/release/{release_id}")


def release_rounds(config: FactoryConfig, run_id: str) -> list[int]:
    """The run's release rounds that have an issue file, in order."""
    folder = github_dir(config, run_id) / RELEASES_DIR
    if not folder.is_dir():
        return []
    found = (_RELEASE_FILE.match(p.name) for p in folder.iterdir())
    return sorted(int(m.group(1)) for m in found if m)


# --- the round ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseGate:
    """One go or no-go round: its issue, its escalation row, and the pack it asks about."""

    run_id: str
    release_id: str
    round: int
    issue_path: Path
    escalation_id: uuid.UUID
    evidence_hash: str
    commit_sha: str
    image_digest: str
    story_keys: tuple[str, ...]
    created: bool = False


def read_pack(evidence_path: Path) -> dict[str, Any]:
    """The evidence ``pack.json`` at ``evidence_path``, checked for its format and label."""
    if not evidence_path.is_file():
        raise ReleaseGateError(f"no evidence pack at {evidence_path}")
    data: dict[str, Any] = json.loads(evidence_path.read_text(encoding="utf-8"))
    if data.get("format") != EVIDENCE_FORMAT:
        raise ReleaseGateError(f"{evidence_path} is not a {EVIDENCE_FORMAT} pack")
    summary = data.get("summary") or {}
    if not str(summary.get("text", "")).startswith(SUMMARY_LABEL):
        raise ReleaseGateError(f"{evidence_path}: the summary does not carry its label")
    for key in ("facts_hash", "commit", "image_digest", "run_id"):
        if not data.get(key):
            raise ReleaseGateError(f"{evidence_path}: no {key}")
    return data


def staging_text(pack: Mapping[str, Any]) -> str:
    """The issue's staging result: the current deploy, its steps, and the scenarios."""
    current = pack["staging"]["current"]
    steps = ", ".join(f"{s['name']} {s['result']}" for s in current.get("steps", []))
    health = ", ".join(f"{h['name']} {h['result']}" for h in current.get("health", []))
    results = pack["hidden_scenarios"].get("scenarios", [])
    passed = sum(1 for r in results if r.get("passed"))
    lines = [
        f"- deploy {current['deploy']}: {current['status']} at commit `{current['commit']}`",
        f"- steps: {steps or 'none'}",
    ]
    if health:
        lines.append(f"- health checks: {health}")
    lines.append(f"- hidden scenarios: {passed} of {len(results)} passed")
    return "\n".join(lines)


def _open_escalations(pack: Mapping[str, Any]) -> list[str]:
    out = []
    for e in pack.get("escalations", []):
        if e.get("status") != "open" or e.get("kind") == "release":
            continue
        where = "/".join(x for x in (e.get("story"), e.get("task")) if x) or "run"
        out.append(f"{e['id']} ({e['kind']}, {e.get('stop_code') or 'no stop code'}, {where})")
    return out


def _verdicts(pack: Mapping[str, Any]) -> list[str]:
    return [f"{name}: {value}" for name, value in pack.get("verdicts", {}).items()]


def _gate(config: FactoryConfig, run_id: str, number: int, *, created: bool) -> ReleaseGate:
    release_id = release_id_for(number)
    path = release_issue_path(config, run_id, release_id)
    spec = json.loads(path.read_text(encoding="utf-8"))["spec"]
    return ReleaseGate(
        run_id=run_id,
        release_id=release_id,
        round=number,
        issue_path=path,
        escalation_id=release_escalation_id(run_id, release_id),
        evidence_hash=str(spec.get("evidence_hash") or ""),
        commit_sha=spec["commit_sha"],
        image_digest=spec["image_digest"],
        story_keys=tuple(spec.get("story_keys") or ()),
        created=created,
    )


def latest_gate(config: FactoryConfig, run_id: str) -> ReleaseGate | None:
    """The run's newest release round, or ``None`` before the first."""
    rounds = release_rounds(config, run_id)
    return _gate(config, run_id, rounds[-1], created=False) if rounds else None


def _ensure_row(session_factory: sessionmaker[Session], gate: ReleaseGate) -> None:
    with session_factory() as db, db.begin():
        if db.get(Escalation, gate.escalation_id) is not None:
            return
        db.add(
            Escalation(
                id=gate.escalation_id,
                run_id=uuid.UUID(gate.run_id),
                kind=EscalationKind.RELEASE,
                status=EscalationStatus.OPEN,
                ids=[],
                question=f"Production go or no-go for {gate.release_id}",
                options=["go", "no-go: <reason>"],
                issue_ref=str(gate.issue_path),
            )
        )


def create_release_gate(
    run_id: str,
    evidence_path: Path,
    config: FactoryConfig,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
    repo: Repository | None = None,
    notify: Callable[[FactoryConfig, str], bool] = notify_owner,
    on_event: EventSink | None = None,
) -> ReleaseGate:
    """Open (or reuse) the release round for the evidence pack at ``evidence_path``.

    The newest round is reused when it asks about the same pack. A newest round that is
    still unanswered for a different pack raises :class:`ReleaseGateError`: one round is
    answered before the next opens. Otherwise round ``n + 1`` opens.
    """
    emit = on_event or _no_event
    run_id = str(uuid.UUID(run_id))
    pack = read_pack(evidence_path)
    if pack["run_id"] != run_id:
        raise ReleaseGateError(f"{evidence_path} is run {pack['run_id']}'s pack, not {run_id}'s")
    clock = now or datetime.now(UTC)
    latest = latest_gate(config, run_id)
    if latest is not None and latest.evidence_hash == pack["facts_hash"]:
        gate = latest
    else:
        if latest is not None and not decision_path(config, run_id, latest.release_id).is_file():
            raise ReleaseGateError(
                f"{latest.release_id} is still waiting for an answer about another evidence pack"
            )
        number = 1 if latest is None else latest.round + 1
        release_id = release_id_for(number)
        spec = ReleaseSpec(
            release_id=release_id,
            run_id=run_id,
            commit_sha=pack["commit"],
            image_digest=pack["image_digest"],
            evidence_path=f"{app_evidence_relpath(run_id)}/{MARKDOWN_FILE}",
            staging_result=staging_text(pack),
            open_escalations=_open_escalations(pack),
            summary=pack["summary"]["text"],
            verdicts=_verdicts(pack),
            evidence_hash=pack["facts_hash"],
            story_keys=[s["key"] for s in pack.get("stories", [])],
        )
        existed = release_issue_path(config, run_id, release_id).is_file()
        create_release_issue(spec, config, now=clock, repo=repo)
        gate = _gate(config, run_id, number, created=not existed)
    _ensure_row(session_factory, gate)
    base = {"kind": "release", "issue_id": gate.release_id, "issue_ref": str(gate.issue_path)}
    if gate.created:
        emit(RELEASE_ISSUE_EVENT, f"{gate.release_id}: go or no-go issue opened", base)
    notify_once(
        config,
        release_notification_path(config, run_id, gate.release_id),
        gate.release_id,
        gate.issue_path,
        base,
        notify=notify,
        now=lambda: clock,
        emit=emit,
        notified_event=RELEASE_NOTIFIED_EVENT,
        id_key="release_id",
    )
    return gate


# --- the answer --------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseDecision:
    """A recorded go or no-go and what it did."""

    run_id: str
    release_id: str
    verdict: Literal["go", "no-go"]
    outcome: Outcome
    reason: str
    author: str
    commit_sha: str
    image_digest: str
    evidence_hash: str
    reopened: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    ignored_keys: tuple[str, ...] = ()
    doc_path: str | None = None
    doc_commit: str | None = None
    escalation_id: str = ""
    decided_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "format": GATE_FORMAT,
            "run_id": self.run_id,
            "release_id": self.release_id,
            "verdict": self.verdict,
            "outcome": self.outcome,
            "reason": self.reason,
            "author": self.author,
            "commit_sha": self.commit_sha,
            "image_digest": self.image_digest,
            "evidence_hash": self.evidence_hash,
            "reopened": list(self.reopened),
            "skipped": list(self.skipped),
            "ignored_keys": list(self.ignored_keys),
            "doc_path": self.doc_path,
            "doc_commit": self.doc_commit,
            "escalation_id": self.escalation_id,
            "decided_at": self.decided_at,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ReleaseDecision:
        if data.get("format") != GATE_FORMAT:
            raise ReleaseGateError(f"not a {GATE_FORMAT} file")
        return cls(
            run_id=data["run_id"],
            release_id=data["release_id"],
            verdict=data["verdict"],
            outcome=data["outcome"],
            reason=data["reason"],
            author=data["author"],
            commit_sha=data["commit_sha"],
            image_digest=data["image_digest"],
            evidence_hash=data["evidence_hash"],
            reopened=tuple(data["reopened"]),
            skipped=tuple(data["skipped"]),
            ignored_keys=tuple(data["ignored_keys"]),
            doc_path=data["doc_path"],
            doc_commit=data["doc_commit"],
            escalation_id=data["escalation_id"],
            decided_at=data["decided_at"],
        )


def read_decision(config: FactoryConfig, run_id: str, release_id: str) -> ReleaseDecision | None:
    path = decision_path(config, run_id, release_id)
    if not path.is_file():
        return None
    return ReleaseDecision.from_json(json.loads(path.read_text(encoding="utf-8")))


def story_keys_in(reason: str, story_keys: Sequence[str]) -> tuple[list[str], list[str]]:
    """The run's story keys a no-go reason names (in order), and the other keys it names
    with one of those keys' project prefixes (a task key, a story of another run)."""
    projects = {key.rsplit("-", 1)[0] for key in story_keys}
    named: list[str] = []
    other: list[str] = []
    for match in _KEY.finditer(reason):
        key = match.group(0)
        if key in story_keys:
            if key not in named:
                named.append(key)
        elif match.group(1) in projects and key not in other:
            other.append(key)
    return named, other


def _decision_doc(
    gate: ReleaseGate, answer: Answer, verdict: str, outcome: Outcome, reopened: Sequence[str]
) -> str:
    effect = {
        "go": "The run goes on to the production deploy of the commit and digest above.",
        "reopen": f"The stories {', '.join(reopened)} are reopened and built again.",
        "end": "The no-go reopens no story of the run, so the run ends.",
    }[outcome]
    lines = [
        f"# {gate.release_id}: {verdict}",
        "",
        f"- Run: `{gate.run_id}`",
        f"- Release issue: `{gate.issue_path.name}`",
        f"- Answered by: {answer.author}",
        f"- Commit: `{gate.commit_sha}`",
        f"- Image digest: `{gate.image_digest}`",
        f"- Evidence pack: `{app_evidence_relpath(gate.run_id)}/{MARKDOWN_FILE}`"
        f" (facts hash `{gate.evidence_hash}`)",
        "",
        "## Answer",
        "",
        "go" if verdict == "go" else f"no-go: {answer.text}",
        "",
        "## Effect",
        "",
        effect,
    ]
    return "\n".join(lines) + "\n"


def _commit_doc(config: FactoryConfig, rel: str, text: str, message: str) -> str | None:
    """Write ``rel`` in the app clone and commit it alone on ``app_default_branch``."""
    app = config.app_dir()
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=app,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if branch != config.app_default_branch:
        raise ReleaseGateError(f"app clone: on {branch or '?'}, not {config.app_default_branch}")
    path = app / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    try:
        return commit_paths(app, [rel], message)
    except WorkspaceError as exc:
        raise ReleaseGateError(f"app clone: {exc}") from exc


def record_release_answer(
    gate: ReleaseGate,
    answer: Answer,
    config: FactoryConfig,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
    on_event: EventSink | None = None,
) -> ReleaseDecision:
    """Record the answer once: rows (one transaction), then the decision file and its
    commit, then the outcome file. Each part is repeat-safe, so an interrupted call is
    finished by the next one."""
    saved = read_decision(config, gate.run_id, gate.release_id)
    if saved is not None:
        return saved
    if answer.verdict not in ("go", "no-go"):
        raise ReleaseGateError(f"{gate.release_id}: {answer.verdict!r} is not a go or no-go")
    emit = on_event or _no_event
    clock = now or datetime.now(UTC)
    verdict: Literal["go", "no-go"] = "go" if answer.verdict == "go" else "no-go"
    named, other = ([], []) if verdict == "go" else story_keys_in(answer.text, gate.story_keys)
    answer_text = "go" if verdict == "go" else f"no-go: {answer.text}"
    rel = f"docs/decisions/{gate.escalation_id}.md"

    run_uuid = uuid.UUID(gate.run_id)
    reopened: list[str] = []
    skipped: list[str] = []
    with session_factory() as db, db.begin():
        row = db.get(Escalation, gate.escalation_id)
        if row is None:
            raise ReleaseGateError(f"{gate.release_id}: no escalations row")
        row.status = EscalationStatus.RESOLVED
        row.answer = answer_text
        row.resolved_at = clock
        if db.scalar(select(Decision).where(Decision.escalation_id == gate.escalation_id)) is None:
            db.add(
                Decision(
                    run_id=run_uuid,
                    escalation_id=gate.escalation_id,
                    title=f"{gate.release_id}: {verdict}",
                    answer=answer_text,
                    doc_path=rel,
                )
            )
        stories = {
            s.jira_key: s
            for s in db.scalars(
                select(StoryRow).where(StoryRow.run_id == run_uuid, StoryRow.jira_key.in_(named))
            )
        }
        for key in named:
            story = stories.get(key)
            if story is None:
                raise ReleaseGateError(f"story {key} has no row in run {gate.run_id}")
            if story.status == StoryStatus.ESCALATED:  # waits on its own escalation
                skipped.append(key)
                continue
            story.status = StoryStatus.NEEDS_REBUILD
            reopened.append(key)
        outcome: Outcome = "go" if verdict == "go" else ("reopen" if reopened else "end")
        if outcome == "end":
            run = db.get(Run, run_uuid)
            if run is None:
                raise ReleaseGateError(f"no runs row for {gate.run_id}")
            run.status = RunStatus.STOPPED
            run.finished_at = clock

    doc_commit = _commit_doc(
        config,
        rel,
        _decision_doc(gate, answer, verdict, outcome, reopened),
        f"decision: {gate.release_id} {verdict} (run {gate.run_id})",
    )
    decision = ReleaseDecision(
        run_id=gate.run_id,
        release_id=gate.release_id,
        verdict=verdict,
        outcome=outcome,
        reason=answer.text,
        author=answer.author,
        commit_sha=gate.commit_sha,
        image_digest=gate.image_digest,
        evidence_hash=gate.evidence_hash,
        reopened=tuple(reopened),
        skipped=tuple(skipped),
        ignored_keys=tuple(other),
        doc_path=rel,
        doc_commit=doc_commit,
        escalation_id=str(gate.escalation_id),
        decided_at=clock.astimezone(UTC).isoformat(),
    )
    path = decision_path(config, gate.run_id, gate.release_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_bytes((json.dumps(decision.to_json(), indent=2) + "\n").encode("utf-8"))
    temp.replace(path)

    base = {"release_id": gate.release_id, "issue_ref": str(gate.issue_path)}
    if verdict == "go":
        emit(RELEASE_GO_EVENT, f"{gate.release_id}: go from {answer.author}", base)
    else:
        emit(
            RELEASE_NO_GO_EVENT,
            f"{gate.release_id}: no-go from {answer.author} ({outcome})",
            {**base, "outcome": outcome, "reopened": reopened, "ignored_keys": other},
        )
    for key in reopened:
        emit(
            STORY_REOPENED_EVENT,
            f"story {key} reopened by the no-go on {gate.release_id}",
            {"story": key, "release_id": gate.release_id},
        )
    return decision


def check_release(
    gate: ReleaseGate,
    config: FactoryConfig,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
    repo: Repository | None = None,
    on_event: EventSink | None = None,
    seen: set[str] | None = None,
) -> ReleaseDecision | None:
    """Look at the round's issue once: its recorded decision, or ``None`` while unanswered."""
    saved = read_decision(config, gate.run_id, gate.release_id)
    if saved is not None:
        return saved
    result = check_issue(gate.issue_path, config, now=now, repo=repo, on_event=on_event, seen=seen)
    if result.answer is None:
        return None
    return record_release_answer(
        gate, result.answer, config, session_factory=session_factory, now=now, on_event=on_event
    )


# --- the stage node ----------------------------------------------------------------------


@dataclass
class EvidenceGateNode:
    """The ``evidence_gate`` stage (stage 8): evidence pack, release round, answer.

    - With no round yet, or after a ``reopen`` whose stories are ``done`` again, it builds
      the evidence pack (:func:`~factory.release.evidence.build_evidence`, summary from
      ``summarizer(run_id)``) and opens the next round.
    - Each call looks at the newest round's issue once. While it has no answer the run is
      ``stopped`` with the round as an open ``release`` escalation; the run resumes at this
      stage (``Command(goto="evidence_gate")``) to look again.
    - ``go``: status ``running``, so the router goes on to ``production``.
    - ``reopen``: the stories go to ``needs_rebuild`` and ``reopened``, so the router goes
      back to ``build``.
    - ``end``: status ``stopped``.

    The newest round is read from its files before anything is rebuilt, so a resumed run
    never rebuilds the pack, whose facts would then include the round's own row.
    """

    config: FactoryConfig
    session_factory: sessionmaker[Session]
    summarizer: Callable[[str], Summarizer | None] | None = None
    scenario_label: Callable[[RunState], str | None] | None = None
    index: Any = None
    repo: Repository | None = None
    notify: Callable[[FactoryConfig, str], bool] = notify_owner
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    on_event: EventSink | None = None
    seen: set[str] = field(default_factory=set)

    def _new_round(self, state: RunState) -> ReleaseGate:
        run_id = state["run_id"]
        summarize = self.summarizer(run_id) if self.summarizer is not None else None
        label = self.scenario_label(state) if self.scenario_label is not None else None
        with self.session_factory() as db:
            pack = build_evidence(
                self.config,
                run_id,
                db,
                summarize=summarize,
                index=self.index,
                scenario_label=label,
                on_event=self.on_event,
            )
        return create_release_gate(
            run_id,
            pack.pack_path,
            self.config,
            session_factory=self.session_factory,
            now=self.now(),
            repo=self.repo,
            notify=self.notify,
            on_event=self.on_event,
        )

    def __call__(self, state: RunState) -> StageUpdate:
        run_id = state["run_id"]
        gate = latest_gate(self.config, run_id)
        decision = None if gate is None else read_decision(self.config, run_id, gate.release_id)
        if gate is None or (decision is not None and self._rebuilt(state, decision)):
            gate = self._new_round(state)
            decision = None
        if decision is None:
            decision = check_release(
                gate,
                self.config,
                session_factory=self.session_factory,
                now=self.now(),
                repo=self.repo,
                on_event=self.on_event,
                seen=self.seen,
            )
        ref: EscalationRef = {
            "id": str(gate.escalation_id),
            "kind": "release",
            "status": "open" if decision is None else "resolved",
        }
        update: StageUpdate = {
            "stage": "evidence_gate",
            "escalations": {str(gate.escalation_id): ref},
        }
        if decision is None:
            update["status"] = "stopped"
        elif decision.outcome == "go":
            update["status"] = "running"
            update["reopened"] = []
        elif decision.outcome == "reopen":
            stories: dict[str, StoryState] = {}
            for key in decision.reopened:
                if key in state["stories"]:
                    story: StoryState = {**state["stories"][key]}
                    story["status"] = "needs_rebuild"
                    stories[key] = story
            update["status"] = "running"
            update["reopened"] = list(decision.reopened)
            update["stories"] = stories
        else:
            update["status"] = "stopped"
            update["reopened"] = []
        return update

    @staticmethod
    def _rebuilt(state: RunState, decision: ReleaseDecision) -> bool:
        """After a reopen: every reopened story is ``done`` again, so a new round is due."""
        if decision.outcome != "reopen":
            return False
        stories = state["stories"]
        return all(k in stories and stories[k]["status"] == "done" for k in decision.reopened)


def make_evidence_gate_node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    **kw: Any,
) -> Node:
    """The stage-8 node, named ``evidence_gate`` (:class:`EvidenceGateNode` has the
    options; ``kw`` are its fields)."""
    gate = EvidenceGateNode(config, session_factory, **kw)

    def evidence_gate(state: RunState) -> StageUpdate:
        return gate(state)

    return evidence_gate


__all__ = [
    "GATE_FORMAT",
    "RELEASE_GO_EVENT",
    "RELEASE_ISSUE_EVENT",
    "RELEASE_NOTIFIED_EVENT",
    "RELEASE_NO_GO_EVENT",
    "RELEASE_PREFIX",
    "STORY_REOPENED_EVENT",
    "EvidenceGateNode",
    "ReleaseDecision",
    "ReleaseGate",
    "ReleaseGateError",
    "check_release",
    "create_release_gate",
    "decision_path",
    "latest_gate",
    "make_evidence_gate_node",
    "read_decision",
    "read_pack",
    "record_release_answer",
    "release_dir",
    "release_escalation_id",
    "release_id_for",
    "release_notification_path",
    "release_rounds",
    "staging_text",
    "story_keys_in",
]
