"""Stage 8's evidence pack, built from tool output only (§7.12, §7.13).

Decision 0090. :func:`build_evidence` does three things:

1. :func:`collect_evidence` reads what the earlier stages saved for the run and turns it
   into plain JSON facts. It reads only files that tools wrote and the database:

   - the run plan (``runs/<run>/plan/plan.json``) and the spec index;
   - the staging deploy (``reports/staging/current.json``, its ``deploy-<n>.json`` and
     ``.log``, and every earlier deploy), which gives the deployed **commit SHA** and the
     **image digest**;
   - the hidden-scenario report (``reports/hidden-scenarios/<label>.json``) and the
     HS-to-AC map (``verifier/<run>/hs_to_ac_map.json``, optional);
   - each story's merged pull request file (``github/prs/<story>.json``), whose merge gate
     holds the merge test results and the traceability report;
   - each task's merge test log (``logs/<story>/<task>.merge-<head12>.log``), and any
     other report under ``reports/`` (cost, scan, rollback), copied when present;
   - the run's ``decisions`` and ``escalations`` rows.

   A required artifact that is missing raises :class:`EvidenceError`, listing every
   missing one. The facts include a **traceability table**: one row per requirement (BR)
   and AC, with the AC's stories, tasks, commits, tests, result, and hidden scenarios.
   It is worked out from the saved reports, and nothing in it is written by a model.

2. :func:`summarize_evidence` puts the summary on top. The text comes from a
   ``summarize`` callable (a model session, wired by stage 8's node). The factory adds the
   :data:`SUMMARY_LABEL`, so the summary is always marked as not evidence. With no
   callable, or when it fails, the summary says it is not available, and the pack is
   still written.

3. :func:`write_evidence` writes ``pack.json``, ``evidence.md``, and copies of the
   source files (``files/``) to ``runs/<run>/reports/evidence/``. It writes the same
   files to ``evidence/<run-id>/`` in the app clone, and commits only those paths on
   ``app_default_branch``. Nothing is pushed.

A rerun is safe (§7.1). When the saved ``pack.json`` has the same ``facts_hash``, it is
returned as it is. The summarizer is not called again, and nothing new is committed.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory.config import FactoryConfig
from factory.db.models import Decision, Escalation, Run, Story, Task
from factory.graph.worktree import WorkspaceError, commit_paths
from factory.observability.events import EventSink
from factory.release.pr import PrError, latest_pr, pr_path, read_pr
from factory.release.staging import StagingError, current_deploy, read_deploy
from factory.release.verifier import (
    HoldoutError,
    HsMapEntry,
    ScenarioReport,
    load_hs_map,
    map_path,
)
from factory.spec import SpecIndex, build_spec_index

EVIDENCE_FORMAT: Final = "factory-evidence/1"
#: Every summary starts with this label (§7.12); the factory adds it, never the model.
SUMMARY_LABEL: Final = "AI-written summary (not evidence):"
NOT_AVAILABLE: Final = "not available"

#: The app repository's evidence folder (§7.13); each run gets ``evidence/<run-id>/``.
APP_EVIDENCE_DIR: Final = "evidence"
PACK_FILE: Final = "pack.json"
MARKDOWN_FILE: Final = "evidence.md"
FILES_DIR: Final = "files"

EVIDENCE_WRITTEN_EVENT: Final = "evidence_written"
EVIDENCE_REUSED_EVENT: Final = "evidence_reused"
SUMMARY_FAILED_EVENT: Final = "evidence_summary_failed"

#: Report folders that :func:`collect_evidence` reads on purpose, so they are not also
#: copied as "other reports".
_KNOWN_REPORTS: Final = ("evidence", "staging", "hidden-scenarios")
_BR = re.compile(r"BR-[0-9]+")
_AC = re.compile(r"AC-[0-9]+")

#: Takes the pack's facts (no summary) and returns the summary's text, without the label.
Summarizer = Callable[[Mapping[str, Any]], str]


class EvidenceError(Exception):
    """The evidence pack cannot be built: ``problems`` names each missing artifact."""

    def __init__(self, problems: Iterable[str]) -> None:
        self.problems: tuple[str, ...] = tuple(problems)
        super().__init__("evidence pack incomplete: " + "; ".join(self.problems))


@dataclass(frozen=True)
class EvidenceFile:
    """One source file copied into the pack: ``name`` is its path under ``files/``."""

    name: str
    source: Path


@dataclass(frozen=True)
class Evidence:
    """What :func:`collect_evidence` found: the facts, and the files to copy."""

    run_id: str
    facts: dict[str, Any]
    files: tuple[EvidenceFile, ...]

    @property
    def facts_hash(self) -> str:
        """SHA-256 of the facts (which include every copied file's SHA-256)."""
        return hashlib.sha256(_canonical(self.facts)).hexdigest()


@dataclass(frozen=True)
class EvidencePack:
    """The written pack: its files in the run and in the app clone, and its commit."""

    run_id: str
    pack_path: Path
    markdown_path: Path
    app_path: Path | None
    app_commit: str | None
    data: dict[str, Any]
    reused: bool = False

    @property
    def summary(self) -> str:
        return str(self.data["summary"]["text"])


# --- paths ------------------------------------------------------------------------------


def evidence_dir(config: FactoryConfig, run_id: str) -> Path:
    """``<workspace_root>/runs/<run-id>/reports/evidence/``."""
    return config.reports_dir(run_id) / "evidence"


def app_evidence_relpath(run_id: str) -> str:
    """The run's folder in the app repository, ``evidence/<run-id>``."""
    return f"{APP_EVIDENCE_DIR}/{uuid.UUID(run_id)}"


def scenario_reports_dir(config: FactoryConfig, run_id: str) -> Path:
    return config.reports_dir(run_id) / "hidden-scenarios"


def merge_log_path(config: FactoryConfig, run_id: str, story: str, task: str, head: str) -> Path:
    """The merge test run's log of one task (``story_test_runs`` label ``merge-<head12>``)."""
    return config.logs_dir(run_id) / story / f"{task}.merge-{head[:12]}.log"


# --- collect ----------------------------------------------------------------------------


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rel(config: FactoryConfig, path: Path) -> str:
    try:
        return path.relative_to(config.workspace_root).as_posix()
    except ValueError:
        return path.as_posix()


def _spec_index(config: FactoryConfig, pack_sha: str | None) -> SpecIndex:
    """The index of the snapshot the run built from, else of ``pack_path``."""
    if pack_sha:
        snapshot = config.pack_snapshot_dir(pack_sha)
        if (snapshot / "build-input").is_dir():
            return build_spec_index(snapshot)
    return build_spec_index(config.pack_path)


def _scenario_report(
    config: FactoryConfig, run_id: str, label: str | None, missing: list[str]
) -> tuple[Path | None, ScenarioReport | None]:
    folder = scenario_reports_dir(config, run_id)
    if label is not None:
        path = folder / f"{label}.json"
        if not path.is_file():
            missing.append(f"hidden scenarios: no report labelled {label!r} in {folder}")
            return None, None
    else:
        found = sorted(folder.glob("*.json")) if folder.is_dir() else []
        if not found:
            missing.append(f"hidden scenarios: no report in {folder}")
            return None, None
        if len(found) > 1:
            names = ", ".join(p.stem for p in found)
            missing.append(f"hidden scenarios: several reports ({names}); name one by label")
            return None, None
        path = found[0]
    data = json.loads(path.read_text(encoding="utf-8"))
    return path, ScenarioReport.from_json(data)


def _hs_map(config: FactoryConfig, run_id: str) -> tuple[Path | None, dict[str, HsMapEntry]]:
    path = map_path(config, run_id)
    if not path.is_file():
        return None, {}
    try:
        return path, load_hs_map(path)
    except HoldoutError as exc:
        raise EvidenceError([f"hidden scenarios: {exc}"]) from exc


def _ac_tests(tests: Mapping[str, str], ac: str) -> list[dict[str, str]]:
    return [
        {"id": test_id, "result": str(result)}
        for test_id, result in sorted(tests.items())
        if test_id == f"@{ac}" or test_id.startswith(f"@{ac}:")
    ]


def traceability_table(
    index: SpecIndex,
    plan: Any,
    stories: Sequence[Mapping[str, Any]],
    hs_map: Mapping[str, HsMapEntry],
    scenarios: ScenarioReport | None,
) -> list[dict[str, Any]]:
    """One row per (BR, AC): stories, tasks, commits, tests, result, hidden scenarios.

    ``stories`` are the pack's story facts (each with its gate's ``tests`` and
    ``traceability``). The AC's BRs are the BR IDs its own text names. A BR no AC names
    gets one row with ``ac: None`` and result ``no AC``. Results: ``pass`` (the
    traceability check found the AC passing and none of its tests failed), ``fail`` (a
    test failed), ``missing`` (no test carries its tag), ``not passing`` (tagged tests,
    none passed), ``not planned`` (no task lists it).
    """
    by_story = {str(s["key"]): s for s in stories}
    passed = {r.hs_id: r.passed for r in scenarios.results} if scenarios else {}
    ids = index.all_ids()
    planned_acs = [ac for task in plan.tasks for ac in task.ac_ids]
    acs = [i for i in ids if _AC.fullmatch(i)]
    acs += sorted({ac for ac in planned_acs if ac not in acs})
    rows: list[dict[str, Any]] = []
    named_brs: set[str] = set()
    for ac in acs:
        try:
            brs = [i for i in index.get_by_id(ac).linked_ids if _BR.fullmatch(i)]
        except KeyError:
            brs = []
        named_brs.update(brs)
        tasks = [t for t in plan.tasks if ac in t.ac_ids]
        story_keys = list(dict.fromkeys(t.story_key for t in tasks))
        commits: list[str] = []
        test_files: list[str] = []
        tests: list[dict[str, str]] = []
        statuses: list[str] = []
        for key in story_keys:
            story = by_story.get(key, {})
            trace = next(
                (a for a in (story.get("traceability") or {}).get("acs", []) if a.get("ac") == ac),
                None,
            )
            statuses.append("missing" if trace is None else str(trace.get("status")))
            if trace is not None:
                commits += [c for c in trace.get("commits", []) if c not in commits]
                test_files += [f for f in trace.get("test_files", []) if f not in test_files]
            tests += _ac_tests(story.get("tests") or {}, ac)
        if not story_keys:
            result = "not planned"
        elif any(t["result"] == "fail" for t in tests):
            result = "fail"
        elif "missing" in statuses:
            result = "missing"
        elif all(s == "passing" for s in statuses):
            result = "pass"
        else:
            result = "not passing"
        hidden = [
            {"hs_id": hs, "passed": passed.get(hs)}
            for hs, entry in sorted(hs_map.items())
            if ac in entry.ac_ids
        ]
        requirements: list[str | None] = list(brs) or [None]
        for br in requirements:
            rows.append(
                {
                    "requirement": br,
                    "ac": ac,
                    "stories": story_keys,
                    "tasks": [t.key for t in tasks],
                    "commits": commits,
                    "test_files": test_files,
                    "tests": tests,
                    "result": result,
                    "hidden_scenarios": hidden,
                }
            )
    for br in (i for i in ids if _BR.fullmatch(i) and i not in named_brs):
        rows.append(
            {
                "requirement": br,
                "ac": None,
                "stories": [],
                "tasks": [],
                "commits": [],
                "test_files": [],
                "tests": [],
                "result": "no AC",
                "hidden_scenarios": [],
            }
        )
    rows.sort(key=lambda r: (r["requirement"] is None, r["requirement"] or "", r["ac"] or ""))
    return rows


def _history(db: Session, run_uuid: uuid.UUID) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    stories = {s.id: s.jira_key for s in db.scalars(select(Story).where(Story.run_id == run_uuid))}
    tasks = {
        t.id: t.jira_key for t in db.scalars(select(Task).where(Task.story_id.in_(list(stories))))
    }
    escalations = [
        {
            "id": str(e.id),
            "kind": e.kind.value,
            "stop_code": None if e.stop_code is None else e.stop_code.value,
            "status": e.status.value,
            "story": None if e.story_id is None else stories.get(e.story_id),
            "task": None if e.task_id is None else tasks.get(e.task_id),
            "ids": list(e.ids),
            "question": e.question,
            "issue_ref": e.issue_ref,
            "answer": e.answer,
            "created_at": e.created_at.isoformat(),
            "resolved_at": None if e.resolved_at is None else e.resolved_at.isoformat(),
        }
        for e in db.scalars(
            select(Escalation)
            .where(Escalation.run_id == run_uuid)
            .order_by(Escalation.created_at, Escalation.id)
        )
    ]
    decisions = [
        {
            "id": str(d.id),
            "escalation_id": None if d.escalation_id is None else str(d.escalation_id),
            "title": d.title,
            "answer": d.answer,
            "doc_path": d.doc_path,
            "created_at": d.created_at.isoformat(),
        }
        for d in db.scalars(
            select(Decision)
            .where(Decision.run_id == run_uuid)
            .order_by(Decision.created_at, Decision.id)
        )
    ]
    return decisions, escalations


def collect_evidence(
    config: FactoryConfig,
    run_id: str,
    db_session: Session,
    *,
    index: SpecIndex | None = None,
    scenario_label: str | None = None,
) -> Evidence:
    """Gather the run's evidence from tool output and the database (§7.12).

    ``scenario_label`` names the hidden-scenario report; without it the run must have
    exactly one. Raises :class:`EvidenceError` naming every missing required artifact:
    the run row, the run plan, a successful staging deploy and its log, the
    hidden-scenario report, and each story's merged pull request with its merge gate.
    """
    from factory.jira.importer import plan_path, read_run_plan

    missing: list[str] = []
    files: list[EvidenceFile] = []
    run_uuid = uuid.UUID(run_id)

    run = db_session.get(Run, run_uuid)
    if run is None:
        missing.append(f"run: no runs row for {run_id}")
    run_plan = read_run_plan(config, run_id)
    if run_plan is None:
        missing.append(f"plan: no {_rel(config, plan_path(config, run_id))}")
    else:
        files.append(EvidenceFile("plan/plan.json", plan_path(config, run_id)))

    try:
        staging = current_deploy(config, run_id)
    except StagingError as exc:
        raise EvidenceError([f"staging: {exc}"]) from exc
    deploys: list[dict[str, Any]] = []
    if staging is None:
        missing.append("staging: no successful deploy (reports/staging/current.json)")
    else:
        if not staging.record_path.is_file():
            missing.append(f"staging: no {_rel(config, staging.record_path)}")
        if not staging.log_path.is_file():
            missing.append(f"staging: no {_rel(config, staging.log_path)}")
        for record in sorted(
            config.staging_dir(run_id).glob("deploy-*.json"),
            key=lambda p: int(p.stem.split("-")[1]) if p.stem.split("-")[1].isdigit() else 0,
        ):
            past = read_deploy(record)
            deploys.append(
                {
                    "deploy": past.deploy,
                    "status": past.status,
                    "commit": past.commit,
                    "digest": past.digest,
                    "failed_step": past.failed_step,
                    "failed_check": past.failed_check,
                    "finished_at": past.finished_at,
                    "record": f"staging/{record.name}",
                }
            )
            files.append(EvidenceFile(f"staging/{record.name}", record))
            if past.log_path.is_file():
                files.append(EvidenceFile(f"staging/{past.log_path.name}", past.log_path))

    report_path, scenarios = _scenario_report(config, run_id, scenario_label, missing)
    if report_path is not None:
        files.append(EvidenceFile(f"hidden-scenarios/{report_path.name}", report_path))
    hs_path, hs_map = _hs_map(config, run_id)
    if hs_path is not None:
        files.append(EvidenceFile("hidden-scenarios/hs_to_ac_map.json", hs_path))

    stories: list[dict[str, Any]] = []
    test_logs: list[dict[str, Any]] = []
    if run_plan is not None:
        for story in run_plan.plan.stories:
            try:
                # The newest pull request: a rebuild round's, once it exists (0137).
                pr = latest_pr(config, run_id, story.key)
            except PrError as exc:
                missing.append(f"{story.key}: {exc}")
                continue
            if pr is None:
                missing.append(f"{story.key}: no pull request file")
                continue
            if pr.get("merged") is not True:
                missing.append(f"{story.key}: pull request not merged")
                continue
            gate = pr.get("gate")
            if not isinstance(gate, Mapping):
                missing.append(f"{story.key}: pull request has no merge gate")
                continue
            ident = str(pr.get("id") or story.key)
            source = pr_path(config, run_id, ident)
            files.append(EvidenceFile(f"prs/{ident}.json", source))
            head = str(gate.get("head") or pr.get("head_sha") or "")
            for task in run_plan.story_tasks(story.key):
                log = merge_log_path(config, run_id, story.key, task.key, head)
                found = log.is_file()
                if found:
                    files.append(EvidenceFile(f"tests/{story.key}/{log.name}", log))
                test_logs.append(
                    {"story": story.key, "task": task.key, "log": _rel(config, log), "found": found}
                )
            stories.append(
                {
                    "key": story.key,
                    "summary": story.summary,
                    "pull_request": ident,
                    "branch": pr.get("head"),
                    "head": head,
                    "merge_commit": pr.get("merge_commit"),
                    "merged_at": pr.get("merged_at"),
                    "url": (pr.get("github") or {}).get("url"),
                    "review_round": gate.get("review_round"),
                    "gate_ok": bool(gate.get("ok")),
                    "tests": dict(gate.get("tests") or {}),
                    "traceability": gate.get("traceability"),
                }
            )

    reports = config.reports_dir(run_id)
    if reports.is_dir():
        for path in sorted(p for p in reports.rglob("*") if p.is_file()):
            rel = path.relative_to(reports)
            if rel.parts[0] not in _KNOWN_REPORTS:
                files.append(EvidenceFile(f"reports/{rel.as_posix()}", path))

    if missing:
        raise EvidenceError(missing)
    assert run is not None and run_plan is not None and staging is not None
    assert scenarios is not None

    decisions, escalations = _history(db_session, run_uuid)
    spec = index if index is not None else _spec_index(config, run.pack_sha)
    table = traceability_table(spec, run_plan.full_plan(), stories, hs_map, scenarios)
    tests_passed = all(r == "pass" for s in stories for r in s["tests"].values())
    facts: dict[str, Any] = {
        "format": EVIDENCE_FORMAT,
        "run_id": run_id,
        "pack_sha": run.pack_sha,
        "commit": staging.commit,
        "image_digest": staging.digest,
        "verdicts": {
            "staging": staging.status,
            "hidden_scenarios_passed": scenarios.passed,
            "stories_merged": len(stories) == len(run_plan.plan.stories),
            "merge_gates_ok": all(s["gate_ok"] for s in stories),
            "tests_passed": tests_passed,
            "traceability_ok": all(bool((s["traceability"] or {}).get("ok")) for s in stories),
            "requirements_passing": all(r["result"] == "pass" for r in table),
            "open_escalations": sum(1 for e in escalations if e["status"] == "open"),
        },
        "staging": {"current": staging.to_json(), "deploys": deploys},
        "hidden_scenarios": scenarios.to_json(),
        "stories": stories,
        "test_logs": test_logs,
        "traceability": table,
        "rebuild_rounds": _rebuild_rounds(config, run_id, run_plan),
        "decisions": decisions,
        "escalations": escalations,
        "files": [
            {
                "path": f"{FILES_DIR}/{f.name}",
                "source": _rel(config, f.source),
                "sha256": _sha256(f.source),
            }
            for f in files
        ],
    }
    return Evidence(run_id, facts, tuple(files))


def _rebuild_rounds(config: FactoryConfig, run_id: str, run_plan: Any) -> list[dict[str, Any]]:
    """Each story's rebuild rounds (decision 0137): the round, its fix task, the report it
    came from, the failed ACs and their categories, and its pull request's merge."""
    from factory.release.rebuild import read_rounds, rebuild_pr_id

    out: list[dict[str, Any]] = []
    for story in run_plan.plan.stories:
        for found in read_rounds(config, run_id, story.key):
            pr = read_pr(config, run_id, rebuild_pr_id(story.key, found.number))
            out.append(
                {
                    "story": story.key,
                    "round": found.number,
                    "task": found.task_key,
                    "report": found.report,
                    "acs": [a.to_json() for a in found.acs],
                    "merged": bool(pr and pr.get("merged") is True),
                    "merge_commit": (pr or {}).get("merge_commit"),
                }
            )
    return out


# --- summary ----------------------------------------------------------------------------


def label_summary(text: str) -> str:
    """``text`` with :data:`SUMMARY_LABEL` in front (once)."""
    body = text.strip()
    if body.startswith(SUMMARY_LABEL):
        body = body[len(SUMMARY_LABEL) :].strip()
    return f"{SUMMARY_LABEL} {body or NOT_AVAILABLE}"


def summarize_evidence(
    evidence: Evidence,
    summarize: Summarizer | None = None,
    *,
    on_event: EventSink | None = None,
) -> dict[str, Any]:
    """The pack's summary block: ``{label, text, available}``. ``text`` always starts with
    :data:`SUMMARY_LABEL`. A failing summarizer gives ``not available`` and one
    :data:`SUMMARY_FAILED_EVENT` naming only the error's class."""
    emit = on_event or (lambda _kind, _message, _data: None)
    if summarize is None:
        return {"label": SUMMARY_LABEL, "text": label_summary(""), "available": False}
    try:
        body = summarize(evidence.facts)
    except Exception as exc:
        emit(
            SUMMARY_FAILED_EVENT,
            "the evidence summary could not be written",
            {"error": type(exc).__name__},
        )
        return {"label": SUMMARY_LABEL, "text": label_summary(""), "available": False}
    available = bool(body.strip())
    return {"label": SUMMARY_LABEL, "text": label_summary(body), "available": available}


# --- write ------------------------------------------------------------------------------


def _cell(value: Any) -> str:
    if value is None or value == []:
        return "—"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(data: Mapping[str, Any]) -> str:
    """``evidence.md``: the labelled summary on top, then the facts as tables."""
    v = data["verdicts"]
    lines = [
        f"# Evidence pack — run {data['run_id']}",
        "",
        f"> **{SUMMARY_LABEL}** {data['summary']['text'][len(SUMMARY_LABEL) :].strip()}",
        "",
        "Everything below this line comes from tool output.",
        "",
        "## Release",
        "",
        f"- Commit: `{data['commit']}`",
        f"- Image digest: `{data['image_digest']}`",
        f"- Pack SHA: `{data['pack_sha']}`" if data.get("pack_sha") else "- Pack SHA: —",
        f"- Staging: {v['staging']}",
        f"- Hidden scenarios passed: {v['hidden_scenarios_passed']}",
        f"- Stories merged: {v['stories_merged']}; merge gates ok: {v['merge_gates_ok']}",
        f"- Tests passed: {v['tests_passed']}; traceability ok: {v['traceability_ok']}",
        f"- Every requirement passing: {v['requirements_passing']}",
        f"- Open escalations: {v['open_escalations']}",
        "",
        "## Traceability",
        "",
        "| Requirement | AC | Stories | Tasks | Commits | Tests | Result | Hidden scenarios |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in data["traceability"]:
        tests = [f"{t['id']} {t['result']}" for t in row["tests"]]
        hidden = [
            f"{h['hs_id']} {'pass' if h['passed'] else 'fail' if h['passed'] is False else '?'}"
            for h in row["hidden_scenarios"]
        ]
        commits = [c[:12] for c in row["commits"]]
        lines.append(
            "| "
            + " | ".join(
                _cell(x)
                for x in (
                    row["requirement"],
                    row["ac"],
                    row["stories"],
                    row["tasks"],
                    commits,
                    tests,
                    row["result"],
                    hidden,
                )
            )
            + " |"
        )
    lines += ["", "## Stories", "", "| Story | Merge commit | Review round | Gate | Tests |"]
    lines.append("|---|---|---|---|---|")
    for s in data["stories"]:
        results = list(s["tests"].values())
        passed = sum(1 for r in results if r == "pass")
        lines.append(
            f"| {_cell(s['key'])} | `{_cell(s['merge_commit'])}` | {_cell(s['review_round'])}"
            f" | {'ok' if s['gate_ok'] else 'not ok'} | {passed} of {len(results)} passed |"
        )
    lines += ["", "## Rebuild rounds", ""]
    if data.get("rebuild_rounds"):
        lines += ["| Story | Round | Task | Report | Failed ACs | Merge commit |"]
        lines.append("|---|---|---|---|---|---|")
        for r in data["rebuild_rounds"]:
            acs = [f"{a['id']} ({a['category']})" for a in r["acs"]]
            lines.append(
                f"| {_cell(r['story'])} | {r['round']} | {_cell(r['task'])} | {_cell(r['report'])}"
                f" | {_cell(acs)} | `{_cell(r['merge_commit'])}` |"
            )
    else:
        lines.append("None.")
    lines += ["", "## Staging deploys", "", "| Deploy | Status | Commit | Digest | Failed |"]
    lines.append("|---|---|---|---|---|")
    for d in data["staging"]["deploys"]:
        failed = d["failed_step"] or d["failed_check"]
        lines.append(
            f"| {d['deploy']} | {d['status']} | `{str(d['commit'])[:12]}` | `{d['digest']}`"
            f" | {_cell(failed)} |"
        )
    hidden = data["hidden_scenarios"]
    lines += [
        "",
        f"## Hidden scenarios (report `{hidden['label']}`)",
        "",
        "| Scenario | Expected | Actual | Passed |",
        "|---|---|---|---|",
    ]
    for r in hidden["scenarios"]:
        lines.append(
            f"| {r['hs_id']} | {_cell(r['expected'])} | {_cell(r['actual'])} | {r['passed']} |"
        )
    lines += ["", "## Decisions", ""]
    if data["decisions"]:
        lines += ["| Title | Answer | Record |", "|---|---|---|"]
        lines += [
            f"| {_cell(d['title'])} | {_cell(d['answer'])} | {_cell(d['doc_path'])} |"
            for d in data["decisions"]
        ]
    else:
        lines.append("None.")
    lines += ["", "## Escalations", ""]
    if data["escalations"]:
        lines += [
            "| Stop code | Kind | Status | Story | Task | IDs | Issue |",
            "|---|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {_cell(e['stop_code'])} | {e['kind']} | {e['status']} | {_cell(e['story'])}"
            f" | {_cell(e['task'])} | {_cell(e['ids'])} | {_cell(e['issue_ref'])} |"
            for e in data["escalations"]
        ]
    else:
        lines.append("None.")
    lines += ["", "## Files", "", "| File | Source | SHA-256 |", "|---|---|---|"]
    lines += [f"| {f['path']} | {f['source']} | `{f['sha256']}` |" for f in data["files"]]
    return "\n".join(lines) + "\n"


def _write_tree(
    folder: Path, data: Mapping[str, Any], markdown: str, files: Sequence[EvidenceFile]
) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    for item in files:
        target = folder / FILES_DIR / item.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item.source, target)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / PACK_FILE).write_bytes(
        (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    )
    (folder / MARKDOWN_FILE).write_bytes(markdown.encode("utf-8"))


def _app_branch(app: Path) -> str:
    out = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=app,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        raise EvidenceError([f"app clone: {app} is not a git repository"])
    return out.stdout.strip()


def write_evidence(
    config: FactoryConfig,
    evidence: Evidence,
    summary: Mapping[str, Any],
    *,
    to_app: bool = True,
    on_event: EventSink | None = None,
) -> EvidencePack:
    """Write the pack to ``reports/evidence/`` and to ``evidence/<run-id>/`` in the app
    clone, committed alone on ``app_default_branch`` (not pushed). The summary comes
    first in ``pack.json``."""
    emit = on_event or (lambda _kind, _message, _data: None)
    if not str(summary.get("text", "")).startswith(SUMMARY_LABEL):
        raise EvidenceError(["summary: the text does not start with the AI-written label"])
    data: dict[str, Any] = {
        "summary": dict(summary),
        **evidence.facts,
        "facts_hash": evidence.facts_hash,
    }
    markdown = render_markdown(data)
    run_dir = evidence_dir(config, evidence.run_id)
    _write_tree(run_dir, data, markdown, evidence.files)

    app_path: Path | None = None
    app_commit: str | None = None
    if to_app:
        app = config.app_dir()
        branch = _app_branch(app)
        if branch != config.app_default_branch:
            raise EvidenceError([f"app clone: on {branch}, not {config.app_default_branch}"])
        rel = app_evidence_relpath(evidence.run_id)
        app_path = app / rel
        _write_tree(app_path, data, markdown, evidence.files)
        try:
            app_commit = commit_paths(app, [rel], f"evidence: run {evidence.run_id}")
        except WorkspaceError as exc:
            raise EvidenceError([f"app clone: {exc}"]) from exc
    emit(
        EVIDENCE_WRITTEN_EVENT,
        f"evidence pack written for run {evidence.run_id}",
        {
            "pack": _rel(config, run_dir / PACK_FILE),
            "app_commit": app_commit,
            "facts_hash": evidence.facts_hash,
        },
    )
    return EvidencePack(
        evidence.run_id,
        run_dir / PACK_FILE,
        run_dir / MARKDOWN_FILE,
        app_path,
        app_commit,
        data,
    )


def read_evidence(config: FactoryConfig, run_id: str) -> dict[str, Any] | None:
    """The run's saved ``pack.json``, or ``None``."""
    path = evidence_dir(config, run_id) / PACK_FILE
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != EVIDENCE_FORMAT:
        raise EvidenceError([f"{path} is not a {EVIDENCE_FORMAT} pack"])
    return data


def build_evidence(
    config: FactoryConfig,
    run_id: str,
    db_session: Session,
    *,
    summarize: Summarizer | None = None,
    index: SpecIndex | None = None,
    scenario_label: str | None = None,
    to_app: bool = True,
    on_event: EventSink | None = None,
) -> EvidencePack:
    """Collect, summarize, and write the run's evidence pack (stage 8, §7.12).

    A saved pack with the same ``facts_hash`` is returned as it is (``reused``), with no
    summarizer call and no new commit.
    """
    emit = on_event or (lambda _kind, _message, _data: None)
    evidence = collect_evidence(
        config, run_id, db_session, index=index, scenario_label=scenario_label
    )
    saved = read_evidence(config, run_id)
    run_dir = evidence_dir(config, run_id)
    app_path = config.app_dir() / app_evidence_relpath(run_id)
    app_saved = (app_path / PACK_FILE).is_file() or not to_app
    if saved is not None and saved.get("facts_hash") == evidence.facts_hash and app_saved:
        emit(EVIDENCE_REUSED_EVENT, f"evidence pack reused for run {run_id}", {})
        return EvidencePack(
            run_id,
            run_dir / PACK_FILE,
            run_dir / MARKDOWN_FILE,
            app_path if to_app else None,
            None,
            saved,
            reused=True,
        )
    summary = summarize_evidence(evidence, summarize, on_event=on_event)
    return write_evidence(config, evidence, summary, to_app=to_app, on_event=on_event)


__all__ = [
    "APP_EVIDENCE_DIR",
    "EVIDENCE_FORMAT",
    "EVIDENCE_REUSED_EVENT",
    "EVIDENCE_WRITTEN_EVENT",
    "NOT_AVAILABLE",
    "SUMMARY_FAILED_EVENT",
    "SUMMARY_LABEL",
    "Evidence",
    "EvidenceError",
    "EvidenceFile",
    "EvidencePack",
    "Summarizer",
    "app_evidence_relpath",
    "build_evidence",
    "collect_evidence",
    "evidence_dir",
    "label_summary",
    "merge_log_path",
    "read_evidence",
    "render_markdown",
    "summarize_evidence",
    "traceability_table",
    "write_evidence",
]
