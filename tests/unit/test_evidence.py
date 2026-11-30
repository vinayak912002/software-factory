"""Stage 8's evidence pack (E4-S3-T1, decision 0090).

The story is built, reviewed ``clean``, and merged by the real stage 4-6 parts with
scripted agents (``test_pr_creation``). The staging deploy record, its log, the
hidden-scenario report, the HS-to-AC map, and the merge test logs are then written in
their saved formats, as the staging runner and the verifier write them.
"""

# ruff: noqa: F811  (test parameters name the fixtures imported from the writer's tests)

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from test_pr_creation import _merge, reviewed, spec_for
from test_write_tests_node import (  # noqa: F401  (pytest fixtures used by name)
    STORY,
    _git,
    config,
    engine,
    index,
    pack,
    run_id,
    session_factory,
    worktree_of,
)

from factory.config import FactoryConfig
from factory.db.models import (
    Decision,
    Escalation,
    EscalationKind,
    EscalationStatus,
    Run,
    StopCode,
)
from factory.graph.worktree import head_commit
from factory.jira.importer import read_run_plan
from factory.release.evidence import (
    EVIDENCE_FORMAT,
    EVIDENCE_REUSED_EVENT,
    EVIDENCE_WRITTEN_EVENT,
    SUMMARY_FAILED_EVENT,
    SUMMARY_LABEL,
    EvidenceError,
    app_evidence_relpath,
    build_evidence,
    collect_evidence,
    evidence_dir,
    label_summary,
    merge_log_path,
    render_markdown,
    traceability_table,
)
from factory.release.pr import create_story_pr
from factory.release.staging import SCHEMA as STAGING_SCHEMA
from factory.release.verifier import (
    MAP_FORMAT,
    Reopened,
    ScenarioReport,
    ScenarioResult,
    map_path,
)
from factory.spec import SpecIndex

DIGEST = "sha256:" + "d" * 64
LABEL = "d" * 12

Events = list[tuple[str, str, dict[str, Any]]]


def deploy_record(run_id: str, deploy: int, commit: str, status: str) -> dict[str, Any]:
    step = {
        "name": "deploy",
        "command": "./deploy.sh",
        "result": "pass" if status == "deployed" else "fail",
        "exitCode": 0 if status == "deployed" else 1,
        "seconds": 1.5,
        "timedOut": False,
    }
    return {
        "schema": STAGING_SCHEMA,
        "runId": run_id,
        "deploy": deploy,
        "commit": commit,
        "digest": DIGEST,
        "digestSource": "given",
        "status": status,
        "health": [],
        "steps": [step],
        "log": f"deploy-{deploy}.log",
        "startedAt": "2026-11-27T10:00:00+00:00",
        "finishedAt": "2026-11-27T10:01:00+00:00",
    }


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))


def staged(config: FactoryConfig, run_id: str) -> str:
    """A failed deploy 1, then deploy 2 of ``main`` passing (``current.json``)."""
    commit = _git(config.app_dir(), "rev-parse", config.app_default_branch)
    folder = config.staging_dir(run_id)
    _write(folder / "deploy-1.json", deploy_record(run_id, 1, commit, "failed"))
    (folder / "deploy-1.log").write_bytes(b"== deploy ==\nboom\n")
    _write(folder / "deploy-2.json", deploy_record(run_id, 2, commit, "deployed"))
    (folder / "deploy-2.log").write_bytes(b"== deploy ==\nok\n")
    _write(folder / "current.json", deploy_record(run_id, 2, commit, "deployed"))
    return commit


def scenario_report(passed: bool = True) -> ScenarioReport:
    return ScenarioReport(
        LABEL,
        (
            ScenarioResult("HS-01", "212.0", "212.0", True),
            ScenarioResult("HS-02", "rejected", "rejected" if passed else "-508.0", passed),
        ),
        Reopened(() if passed else ("AC-003",), () if passed else (STORY,)),
    )


def verified(config: FactoryConfig, run_id: str, *, label: str = LABEL) -> None:
    folder = config.reports_dir(run_id) / "hidden-scenarios"
    _write(folder / f"{label}.json", scenario_report().to_json())
    _write(
        map_path(config, run_id),
        {
            "format": MAP_FORMAT,
            "run_id": run_id,
            "pack_sha": "p",
            "scenarios": {
                "HS-01": {"acs": ["AC-001"], "tests": [{"file": "test_hs.py", "name": "t_hs_01"}]},
                "HS-02": {"acs": ["AC-003"], "tests": [{"file": "test_hs.py", "name": "t_hs_02"}]},
            },
        },
    )


def merged(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> str:
    """The story merged into ``main``, with one merge test log per task. Returns HEAD."""
    reviewed(config, session_factory, index, run_id)
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    head = head_commit(worktree)
    assert _merge(config, run_id).status == "merged"
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    for task in run_plan.plan.tasks_of(STORY):
        log = merge_log_path(config, run_id, STORY, task.key, head)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_bytes(f"{task.key}: 1 passed\n".encode())
    return head


def released(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> str:
    merged(config, session_factory, index, run_id)
    commit = staged(config, run_id)
    verified(config, run_id)
    return commit


class Summary:
    def __init__(self, text: str = "Release looks complete.", fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls: list[Mapping[str, Any]] = []

    def __call__(self, facts: Mapping[str, Any]) -> str:
        self.calls.append(facts)
        if self.fail:
            raise RuntimeError("model said no; secret=abc123")
        return self.text


def build(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    run_id: str,
    events: Events | None = None,
    **kw: Any,
) -> Any:
    sink = None
    if events is not None:

        def sink(kind: str, message: str, data: dict[str, Any]) -> None:
            events.append((kind, message, data))

    with session_factory() as db:
        return build_evidence(config, run_id, db, on_event=sink, **kw)


# --- the pack ---------------------------------------------------------------------------


def test_pack_holds_commit_digest_tests_staging_traceability_and_history(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    commit = released(config, session_factory, index, run_id)
    with session_factory() as db, db.begin():
        esc = Escalation(
            run_id=uuid.UUID(run_id),
            kind=EscalationKind.ESCALATION,
            stop_code=StopCode.MISSING_INFO,
            status=EscalationStatus.RESOLVED,
            ids=["BR-02"],
            question="Which bound?",
            answer="Answer: -273.15",
        )
        db.add(esc)
        db.flush()
        db.add(
            Decision(
                run_id=uuid.UUID(run_id),
                escalation_id=esc.id,
                title="Lower bound",
                answer="-273.15",
                doc_path="docs/decisions/x.md",
            )
        )
    summary = Summary()
    events: Events = []
    pack = build(config, session_factory, run_id, events, summarize=summary)

    assert pack.pack_path == config.runs_dir(run_id) / "reports" / "evidence" / "pack.json"
    data = json.loads(pack.pack_path.read_text(encoding="utf-8"))
    assert next(iter(data)) == "summary"  # the summary is on top
    assert data["summary"]["text"] == f"{SUMMARY_LABEL} Release looks complete."
    assert data["summary"]["available"] is True
    assert data["format"] == EVIDENCE_FORMAT
    assert data["commit"] == commit
    assert data["image_digest"] == DIGEST
    assert data["verdicts"] == {
        "staging": "deployed",
        "hidden_scenarios_passed": True,
        "stories_merged": True,
        "merge_gates_ok": True,
        "tests_passed": True,
        "traceability_ok": True,
        "requirements_passing": True,
        "open_escalations": 0,
    }
    assert [d["deploy"] for d in data["staging"]["deploys"]] == [1, 2]
    assert data["staging"]["current"]["deploy"] == 2
    assert data["hidden_scenarios"]["label"] == LABEL

    (story,) = data["stories"]
    assert story["key"] == STORY
    assert story["merge_commit"] == commit
    assert story["tests"] and set(story["tests"].values()) == {"pass"}
    assert story["traceability"]["ok"] is True
    assert all(log["found"] for log in data["test_logs"])

    rows = {(r["requirement"], r["ac"]): r for r in data["traceability"]}
    assert set(rows) == {
        ("BR-01", "AC-001"),
        ("BR-01", "AC-002"),
        ("BR-02", "AC-003"),
        ("BR-03", "AC-004"),
    }
    row = rows[("BR-02", "AC-003")]
    assert row["result"] == "pass" and row["stories"] == [STORY]
    assert row["tasks"] and row["commits"] and row["test_files"]
    assert row["tests"] == [{"id": "@AC-003", "result": "pass"}]
    assert row["hidden_scenarios"] == [{"hs_id": "HS-02", "passed": True}]

    assert [e["question"] for e in data["escalations"]] == ["Which bound?"]
    assert data["escalations"][0]["stop_code"] == StopCode.MISSING_INFO.value
    assert [d["title"] for d in data["decisions"]] == ["Lower bound"]

    copied = {f["path"] for f in data["files"]}
    assert {
        "files/plan/plan.json",
        "files/staging/deploy-1.json",
        "files/staging/deploy-1.log",
        "files/staging/deploy-2.json",
        "files/staging/deploy-2.log",
        f"files/hidden-scenarios/{LABEL}.json",
        "files/hidden-scenarios/hs_to_ac_map.json",
        f"files/prs/{STORY}.json",
    } <= copied
    assert any(p.startswith(f"files/tests/{STORY}/") for p in copied)
    folder = evidence_dir(config, run_id)
    for entry in data["files"]:
        assert (folder / entry["path"]).is_file()
    assert (folder / "files" / "staging" / "deploy-2.log").read_bytes() == b"== deploy ==\nok\n"

    md = pack.markdown_path.read_text(encoding="utf-8")
    assert md.splitlines()[2] == f"> **{SUMMARY_LABEL}** Release looks complete."
    assert DIGEST in md and commit in md and "| BR-02 | AC-003 |" in md
    assert [k for k, _m, _d in events] == [EVIDENCE_WRITTEN_EVENT]
    assert summary.calls and "summary" not in summary.calls[0]


def test_the_pack_is_committed_alone_to_the_app_repos_evidence_folder(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    commit = released(config, session_factory, index, run_id)
    pack = build(config, session_factory, run_id)

    app = config.app_dir()
    rel = app_evidence_relpath(run_id)
    assert rel == f"evidence/{run_id}"
    assert pack.app_path == app / rel
    assert pack.app_commit == _git(app, "rev-parse", "main")
    assert _git(app, "log", "-1", "--format=%s") == f"evidence: run {run_id}"
    assert _git(app, "rev-parse", "main~1") == commit
    changed = _git(app, "diff", "--name-only", "main~1", "main").splitlines()
    assert changed and all(p.startswith(f"{rel}/") for p in changed)
    assert f"{rel}/pack.json" in changed and f"{rel}/evidence.md" in changed
    assert (app / rel / "pack.json").read_bytes() == pack.pack_path.read_bytes()
    assert _git(app, "status", "--porcelain") == ""


def test_a_rerun_reuses_the_pack_without_a_new_summary_or_commit(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    first = build(config, session_factory, run_id, summarize=Summary())
    main = _git(config.app_dir(), "rev-parse", "main")

    summary = Summary("Different words.")
    events: Events = []
    again = build(config, session_factory, run_id, events, summarize=summary)
    assert again.reused and not summary.calls
    assert again.data == first.data
    assert _git(config.app_dir(), "rev-parse", "main") == main
    assert [k for k, _m, _d in events] == [EVIDENCE_REUSED_EVENT]

    # New evidence (another escalation) gives a new pack and a new commit.
    with session_factory() as db, db.begin():
        db.add(
            Escalation(
                run_id=uuid.UUID(run_id),
                kind=EscalationKind.RELEASE,
                status=EscalationStatus.OPEN,
                question="go?",
            )
        )
    third = build(config, session_factory, run_id, summarize=summary)
    assert not third.reused and summary.calls
    assert third.data["verdicts"]["open_escalations"] == 1
    assert _git(config.app_dir(), "rev-parse", "main~1") == main


# --- the label --------------------------------------------------------------------------


def test_without_a_summarizer_the_label_says_not_available(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    pack = build(config, session_factory, run_id, to_app=False)
    assert pack.summary == f"{SUMMARY_LABEL} not available"
    assert pack.data["summary"]["available"] is False
    assert pack.app_path is None and pack.app_commit is None
    assert not (config.app_dir() / "evidence").exists()


def test_a_failing_summarizer_still_writes_a_labelled_pack(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    events: Events = []
    pack = build(config, session_factory, run_id, events, summarize=Summary(fail=True))
    assert pack.summary == f"{SUMMARY_LABEL} not available"
    assert [k for k, _m, _d in events] == [SUMMARY_FAILED_EVENT, EVIDENCE_WRITTEN_EVENT]
    assert events[0][2] == {"error": "RuntimeError"}
    assert "abc123" not in json.dumps(events)


def test_the_label_is_added_once() -> None:
    assert label_summary("All good.") == f"{SUMMARY_LABEL} All good."
    assert label_summary(f"{SUMMARY_LABEL} All good.") == f"{SUMMARY_LABEL} All good."
    assert label_summary("  ") == f"{SUMMARY_LABEL} not available"


# --- missing artifacts ------------------------------------------------------------------


def _collect(config: FactoryConfig, session_factory: sessionmaker[Session], run_id: str) -> Any:
    with session_factory() as db:
        return collect_evidence(config, run_id, db)


def test_missing_artifacts_raise_naming_each_one(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    reviewed(config, session_factory, index, run_id)  # built, never merged or deployed
    worktree = worktree_of(config, run_id)
    create_story_pr(spec_for(config, run_id, worktree), config, worktree=worktree)
    with pytest.raises(EvidenceError) as caught:
        _collect(config, session_factory, run_id)
    problems = caught.value.problems
    assert any(p.startswith("staging: no successful deploy") for p in problems)
    assert any(p.startswith("hidden scenarios: no report") for p in problems)
    assert f"{STORY}: pull request not merged" in problems
    assert not evidence_dir(config, run_id).exists()


@pytest.mark.parametrize("remove", ["current", "log", "report", "pr", "plan"])
def test_each_required_artifact_is_checked(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    index: SpecIndex,
    run_id: str,
    remove: str,
) -> None:
    released(config, session_factory, index, run_id)
    runs = config.runs_dir(run_id)
    target = {
        "current": runs / "reports" / "staging" / "current.json",
        "log": runs / "reports" / "staging" / "deploy-2.log",
        "report": runs / "reports" / "hidden-scenarios" / f"{LABEL}.json",
        "pr": runs / "github" / "prs" / f"{STORY}.json",
        "plan": runs / "plan" / "plan.json",
    }[remove]
    target.unlink()
    expected = {
        "current": "staging: no successful deploy",
        "log": "staging: no ",
        "report": "hidden scenarios: no report",
        "pr": f"{STORY}: no pull request file",
        "plan": "plan: no ",
    }[remove]
    with pytest.raises(EvidenceError) as caught:
        _collect(config, session_factory, run_id)
    assert any(p.startswith(expected) for p in caught.value.problems), caught.value.problems


def test_an_unknown_run_raises(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    other = str(uuid.uuid4())
    shutil.copytree(config.runs_dir(run_id), config.runs_dir(other))
    with session_factory() as db:
        assert db.get(Run, uuid.UUID(other)) is None
    with pytest.raises(EvidenceError, match="no runs row"):
        _collect(config, session_factory, other)


def test_several_scenario_reports_need_a_label(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    folder = config.reports_dir(run_id) / "hidden-scenarios"
    shutil.copyfile(folder / f"{LABEL}.json", folder / "older.json")
    with pytest.raises(EvidenceError, match="several reports"):
        _collect(config, session_factory, run_id)
    with session_factory() as db:
        evidence = collect_evidence(config, run_id, db, scenario_label=LABEL)
    assert evidence.facts["hidden_scenarios"]["label"] == LABEL
    with session_factory() as db, pytest.raises(EvidenceError, match="no report labelled"):
        collect_evidence(config, run_id, db, scenario_label="nope")


def test_a_missing_merge_log_is_listed_not_fatal(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    head = merged(config, session_factory, index, run_id)
    staged(config, run_id)
    verified(config, run_id)
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    task = run_plan.plan.tasks_of(STORY)[0]
    merge_log_path(config, run_id, STORY, task.key, head).unlink()
    evidence = _collect(config, session_factory, run_id)
    logs = {log["task"]: log["found"] for log in evidence.facts["test_logs"]}
    assert logs[task.key] is False and sum(logs.values()) == len(logs) - 1


def test_other_reports_are_copied(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    _write(config.reports_dir(run_id) / "cost.json", {"total_usd": 0.05})
    evidence = _collect(config, session_factory, run_id)
    assert "files/reports/cost.json" in {f["path"] for f in evidence.facts["files"]}


# --- traceability table -----------------------------------------------------------------


def test_table_marks_failing_missing_and_unplanned_requirements(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    released(config, session_factory, index, run_id)
    evidence = _collect(config, session_factory, run_id)
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None
    story = dict(evidence.facts["stories"][0])
    story["tests"] = {**story["tests"], "@AC-001": "fail"}
    trace = json.loads(json.dumps(story["traceability"]))
    for ac in trace["acs"]:
        if ac["ac"] == "AC-002":
            ac["status"] = "missing"
        if ac["ac"] == "AC-004":
            ac["status"] = "not_passing"
    story["traceability"] = trace
    rows = traceability_table(index, run_plan.plan, [story], {}, scenario_report(passed=False))
    result = {r["ac"]: r["result"] for r in rows}
    assert result == {
        "AC-001": "fail",
        "AC-002": "missing",
        "AC-003": "pass",
        "AC-004": "not passing",
    }
    assert all(r["hidden_scenarios"] == [] for r in rows)
    # No story ran: every AC is still listed, as missing.
    empty = traceability_table(index, run_plan.plan, [], {}, None)
    assert {r["result"] for r in empty} == {"missing"}


# --- rebuild rounds (E4-S2-T5, decision 0137) -------------------------------------------


def test_a_rebuilt_story_uses_its_newest_pull_request_and_lists_the_round(
    config: FactoryConfig, session_factory: sessionmaker[Session], index: SpecIndex, run_id: str
) -> None:
    from factory.release.pr import pr_path, read_pr
    from factory.release.rebuild import RebuildAc, RebuildRound, round_path

    released(config, session_factory, index, run_id)
    found = RebuildRound(STORY, 1, (RebuildAc("AC-001", "crashed"),), "abc", ("HS-01",))
    _write(round_path(config, run_id, STORY, 1), found.to_json())
    first = read_pr(config, run_id, STORY)
    assert first is not None
    second = {**first, "id": f"{STORY}-r1", "merged": False, "merge_commit": None}
    _write(pr_path(config, run_id, f"{STORY}-r1"), second)

    # Open: the story's newest pull request is not merged yet.
    with pytest.raises(EvidenceError, match="pull request not merged"):
        _collect(config, session_factory, run_id)

    _write(
        pr_path(config, run_id, f"{STORY}-r1"),
        {**second, "merged": True, "merge_commit": "f" * 40},
    )
    facts = _collect(config, session_factory, run_id).facts
    [story] = facts["stories"]
    assert story["pull_request"] == f"{STORY}-r1" and story["merge_commit"] == "f" * 40
    assert f"files/prs/{STORY}-r1.json" in [f["path"] for f in facts["files"]]
    assert facts["rebuild_rounds"] == [
        {
            "story": STORY,
            "round": 1,
            "task": f"{STORY}-R1",
            "report": "abc",
            "acs": [{"id": "AC-001", "category": "crashed"}],
            "merged": True,
            "merge_commit": "f" * 40,
        }
    ]
    assert "HS-01" not in json.dumps(facts["rebuild_rounds"])
    markdown = render_markdown({**facts, "summary": {"text": f"{SUMMARY_LABEL} x"}})
    assert f"| {STORY} | 1 | {STORY}-R1 | abc | AC-001 (crashed) |" in markdown
