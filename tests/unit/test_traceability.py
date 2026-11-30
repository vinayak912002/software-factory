"""The traceability check (E3-S6-T1; decision 0070)."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from factory.checks.traceability import (
    Commit,
    TraceabilityError,
    check_traceability,
    link_commits,
    main,
    read_commits,
    results_from_runs,
)
from factory.escalation.resume import decision_commit_subject
from factory.jira.importer import RunPlan
from factory.jira.plan_loader import Epic, JiraPlan, Story, Task, TestId
from factory.rpi.implement import commit_message
from factory.rpi.schemas import ImplementationPlan, PlanStep


def _task(key: str, story: str, acs: tuple[str, ...], files: tuple[str, ...]) -> Task:
    return Task(
        key=key,
        id=f"1{key[-1]}",
        summary=f"task {key}",
        story_key=story,
        layer="domain",
        risk="low",
        files=files,
        ac_ids=acs,
        br_ids=(),
        test_ids=tuple(TestId(ac) for ac in acs),
        depends_on=(),
        checklist=(),
    )


T1 = _task("APP-3", "APP-2", ("AC-001", "AC-002"), ("src/app/convert.py",))
T2 = _task("APP-4", "APP-2", ("AC-003",), ("src/app/audit.py",))
OTHER = _task("APP-6", "APP-5", ("AC-004",), ("src/app/other.py",))
PLAN = JiraPlan(
    epics=(Epic("APP-1", "10", "epic"),),
    stories=(Story("APP-2", "11", "story", "APP-1"), Story("APP-5", "12", "other", "APP-1")),
    tasks=(T1, T2, OTHER),
)

ALL_PASS = {"@AC-001": "pass", "@AC-002:unit": "pass", "@AC-003": "pass"}

TESTS_TEXT = """\
# @AC-001
def test_ac_001__converts(): ...

# @AC-002:unit
def test_ac_002__unit__rounds(): ...

# @AC-003
def test_ac_003__audits(): ...
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    _git(repo, "add", "--all")
    _git(repo, "commit", "--allow-empty", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A story branch: base commit, the test writer's tests, then each task's commit."""
    repo = tmp_path / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, {"README.md": "app\n", "plan/plan.md": "plan\n"}, "Initial commit")
    _git(repo, "checkout", "-q", "-b", "story/APP-2-story")
    _commit(repo, {"tests/test_story.py": TESTS_TEXT}, "APP-2: tests from test writer session 1")
    _commit(repo, {"src/app/convert.py": "x = 1\n"}, "APP-3 13: task APP-3\n\nCites: AC-001")
    _commit(repo, {"src/app/audit.py": "y = 1\n"}, "APP-4 14: task APP-4")
    return repo


def test_full_coverage_passes(repo: Path) -> None:
    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert report.ok
    assert report.problems() == []
    assert report.passing_acs == ("AC-001", "AC-002", "AC-003")
    assert report.missing_acs == report.not_passing_acs == ()
    assert report.unlinked_commits == ()
    assert len(report.linked_commits) == 3
    by_ac = {a.ac_id: a for a in report.acs}
    assert by_ac["AC-001"].test_files == ("tests/test_story.py",)
    assert by_ac["AC-002"].passing_tests == ("@AC-002:unit",)
    # AC → the commit of the task that lists it (for the evidence table).
    assert by_ac["AC-001"].commits == (report.linked_commits[1],)
    assert by_ac["AC-003"].commits == (report.linked_commits[2],)
    data = report.to_json()
    assert data["ok"] is True and data["story"] == "APP-2"
    assert data["head"] == _git(repo, "rev-parse", "HEAD")
    assert data["base"] == _git(repo, "rev-parse", "main")


def test_file_changed_without_story_id_fails(repo: Path) -> None:
    sha = _commit(repo, {"src/app/convert.py": "x = 2\n"}, "tidy up convert")

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert not report.ok
    (unlinked,) = report.unlinked_commits
    assert unlinked.sha == sha
    assert unlinked.files == ("src/app/convert.py",)
    assert "does not start with a Jira" in unlinked.reason
    assert report.problems() == [f"commit {sha[:12]} 'tidy up convert': {unlinked.reason}"]
    # The ACs themselves are still fine.
    assert report.passing_acs == ("AC-001", "AC-002", "AC-003")


@pytest.mark.parametrize(
    ("subject", "reason"),
    [
        ("APP-99 1: unknown", "APP-99 is not a story or task of the plan"),
        ("APP-6 16: other story's task", "APP-6 belongs to story APP-5, not APP-2"),
        ("APP-5: other story", "APP-5 belongs to story APP-5, not APP-2"),
        ("Fix APP-3 later in the subject", "does not start with a Jira"),
        ("APP-30 1: key prefix only", "APP-30 is not a story or task of the plan"),
    ],
)
def test_wrong_or_unknown_key_is_unlinked(repo: Path, subject: str, reason: str) -> None:
    _commit(repo, {"src/app/audit.py": "y = 2\n"}, subject)

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    (unlinked,) = report.unlinked_commits
    assert reason in unlinked.reason


def test_whole_run_accepts_any_story_of_the_plan(repo: Path) -> None:
    _commit(
        repo, {"src/app/other.py": "z = 1\n", "tests/test_other.py": "# @AC-004\n"}, "APP-6 16: x"
    )

    report = check_traceability(
        repo, PLAN, {**ALL_PASS, "@AC-004:api": "pass"}, base="main", story_key=None
    )

    assert report.ok
    assert report.passing_acs == ("AC-001", "AC-002", "AC-003", "AC-004")


def test_commit_changing_no_file_is_skipped(repo: Path) -> None:
    _commit(repo, {}, "no key and no change")

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert report.ok
    assert len(report.linked_commits) == 3


def test_ac_with_no_test_fails(repo: Path) -> None:
    _commit(
        repo,
        {"tests/test_story.py": TESTS_TEXT.replace("# @AC-003\n", "")},
        "APP-2: tests from test writer session 2",
    )

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert not report.ok
    assert report.missing_acs == ("AC-003",)
    assert report.passing_acs == ("AC-001", "AC-002")
    assert report.problems() == ["AC-003: no test file carries @AC-003"]


def test_ac_with_no_passing_result_fails(repo: Path) -> None:
    results = {"@AC-001": "pass", "@AC-002:unit": "fail"}

    report = check_traceability(repo, PLAN, results, base="main", story_key="APP-2")

    assert not report.ok
    assert report.not_passing_acs == ("AC-002", "AC-003")
    assert report.problems() == ["AC-002: no test for it passed", "AC-003: no test for it passed"]


def test_one_passing_slice_is_enough(repo: Path) -> None:
    results = {**ALL_PASS, "@AC-002:unit": "fail", "@AC-002:api": "pass"}

    report = check_traceability(repo, PLAN, results, base="main", story_key="APP-2")

    assert report.ok
    assert {a.ac_id: a for a in report.acs}["AC-002"].passing_tests == ("@AC-002:api",)


def test_tags_do_not_match_longer_ids(repo: Path) -> None:
    _commit(
        repo,
        {"tests/test_story.py": TESTS_TEXT.replace("# @AC-003\n", "# @AC-0031\n")},
        "APP-2: tests from test writer session 2",
    )
    results = {**ALL_PASS, "@AC-0031": "pass"}

    report = check_traceability(repo, PLAN, results, base="main", story_key="APP-2")

    assert report.missing_acs == ("AC-003",)


def test_tests_are_read_from_head_not_the_working_tree(repo: Path) -> None:
    (repo / "tests" / "test_extra.py").write_text("# @AC-009\n", encoding="utf-8")
    (repo / "tests" / "test_story.py").write_bytes(b"emptied, not committed\n")

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert report.ok


def test_test_paths_limit_where_tags_count(repo: Path) -> None:
    report = check_traceability(
        repo, PLAN, ALL_PASS, base="main", story_key="APP-2", test_paths=("spec/",)
    )

    assert report.missing_acs == ("AC-001", "AC-002", "AC-003")


def test_factory_commit_subjects_link() -> None:
    plan = ImplementationPlan(
        steps=[PlanStep(description="do it", cited_ids=["AC-001"])],
        files=["src/app/convert.py"],
        test_ids=["@AC-001"],
    )
    commits = [
        Commit("a" * 40, "APP-2: tests from test writer session 1", ("tests/t.py",)),
        Commit("b" * 40, commit_message(T1, plan, "s").splitlines()[0], ("src/app/convert.py",)),
        Commit("c" * 40, "APP-2 fix round 1: address code review round 1", ("src/app/x.py",)),
        Commit("d" * 40, decision_commit_subject("APP-3", DECISION_ID), (DECISION_DOC,)),
    ]

    linked, unlinked = link_commits(commits, PLAN, "APP-2")

    assert unlinked == []
    assert [key for _, key in linked] == ["APP-2", "APP-3", "APP-2", "APP-3"]


def test_a_rebuild_tasks_commit_links_through_the_full_plan() -> None:
    """Decision 0137: ``<story>-R<n>`` is a task of the run plan's ``rebuild`` list."""
    fix = replace(T1, key="APP-2-R1", id="rebuild-1", ac_ids=("AC-001",))
    commits = [Commit("e" * 40, "APP-2-R1 rebuild-1: Fix after a check", ("src/app/convert.py",))]
    full = RunPlan("APP", "h", PLAN, rebuild=(fix,)).full_plan()

    linked, unlinked = link_commits(commits, full, "APP-2")
    assert unlinked == [] and [key for _, key in linked] == ["APP-2-R1"]

    # Without the rebuild task in the plan the key is unknown, not cut to ``APP-2``.
    linked, unlinked = link_commits(commits, PLAN, "APP-2")
    assert linked == [] and "APP-2-R1 is not a story or task" in unlinked[0].reason


DECISION_ID = "c61bcfce-07ee-49f1-a14e-6d075535cb77"
DECISION_DOC = f"docs/decisions/{DECISION_ID}.md"
OTHER_ID = "ddbd5993-c0f5-5fd9-8341-bcc0a36afa0d"


def _decision_text(story: str, task: str = "none") -> str:
    return (
        f"# Owner's answer to escalation {DECISION_ID}\n\n- Stop code: STUCK-CONFLICT\n"
        f"- Run: r\n- Story: {story}\n- Task: {task}\n\n## Answer\n\nyes\n"
    )


def test_keyless_decision_record_commit_links_to_its_story(repo: Path) -> None:
    # Runs before decision 0118 committed owner answers with no leading key.
    _commit(repo, {DECISION_DOC: _decision_text("APP-2", "APP-3")}, OLD_SUBJECT)

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert report.ok, report.problems()
    assert len(report.linked_commits) == 4


OLD_SUBJECT = f"Record the owner's answer to escalation {DECISION_ID}"


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        # Another story's record.
        ({DECISION_DOC: _decision_text("APP-5")}, "APP-5 belongs to story APP-5, not APP-2"),
        # A story the plan does not have.
        ({DECISION_DOC: _decision_text("APP-9")}, "APP-9 is not a story or task of the plan"),
        # A record that names no story.
        ({DECISION_DOC: "# notes\n"}, "does not start with a Jira story or task key"),
        # A code file alongside the record.
        (
            {DECISION_DOC: _decision_text("APP-2"), "src/app/convert.py": "x = 2\n"},
            "does not start with a Jira story or task key",
        ),
        # Any other file under docs/decisions/.
        ({"docs/decisions/notes.md": _decision_text("APP-2")}, "does not start with a Jira"),
        # Two records of different stories.
        (
            {
                DECISION_DOC: _decision_text("APP-2"),
                f"docs/decisions/{OTHER_ID}.md": _decision_text("APP-5"),
            },
            "does not start with a Jira story or task key",
        ),
    ],
)
def test_keyless_decision_record_commit_must_name_this_story(
    repo: Path, files: dict[str, str], reason: str
) -> None:
    _commit(repo, files, OLD_SUBJECT)

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    assert not report.ok
    [unlinked] = report.unlinked_commits
    assert reason in unlinked.reason


def test_removed_decision_record_is_not_linked(repo: Path) -> None:
    _commit(repo, {DECISION_DOC: _decision_text("APP-2")}, "APP-3 13: record")
    (repo / DECISION_DOC).unlink()
    _commit(repo, {}, OLD_SUBJECT)

    report = check_traceability(repo, PLAN, ALL_PASS, base="main", story_key="APP-2")

    [unlinked] = report.unlinked_commits
    assert unlinked.files == (DECISION_DOC,)


def test_merge_commit_files_are_its_first_parent_changes(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, {"src/app/side.py": "s = 1\n"}, "APP-4 14: side change")
    _git(repo, "checkout", "-q", "story/APP-2-story")
    _git(repo, "-c", "core.editor=true", "merge", "-q", "--no-ff", "-m", "merge side", "side")

    commits = read_commits(repo, "main")

    merge = commits[-1]
    assert merge.subject == "merge side"
    assert merge.files == ("src/app/side.py",)


def test_errors(repo: Path) -> None:
    with pytest.raises(TraceabilityError, match="APP-404 is not in the plan"):
        check_traceability(repo, PLAN, {}, base="main", story_key="APP-404")
    with pytest.raises(TraceabilityError, match="nope"):
        check_traceability(repo, PLAN, {}, base="nope", story_key="APP-2")


def test_results_from_runs_later_wins() -> None:
    first = {"tests": [{"id": "@AC-001", "result": "fail"}, {"id": "@AC-002", "result": "pass"}]}
    second = {"tests": {"@AC-001": "pass", "@AC-003": "skipped"}}

    assert results_from_runs([first, second]) == {"@AC-001": "pass", "@AC-002": "pass"}
    assert results_from_runs([second, first]) == {"@AC-001": "fail", "@AC-002": "pass"}


def test_script(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps(RunPlan("APP", "h", PLAN).to_json()), encoding="utf-8")
    good = tmp_path / "tests-attempt-1.json"
    good.write_text(json.dumps({"tests": [{"id": k, "result": v} for k, v in ALL_PASS.items()]}))
    bad = tmp_path / "tests-attempt-2.json"
    bad.write_text(json.dumps({"tests": [{"id": "@AC-003", "result": "fail"}]}))
    common = ["--repo", str(repo), "--base", "main", "--plan", str(plan_file), "--story", "APP-2"]

    assert main([*common, "--results", str(good)]) == 0
    assert capsys.readouterr().out == "TRACEABLE\n"

    assert main([*common, "--results", str(good), str(bad)]) == 1
    assert capsys.readouterr().out == "NOT TRACEABLE\n  AC-003: no test for it passed\n"

    assert main([*common, "--results", str(good), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passing_acs"] == ["AC-001", "AC-002", "AC-003"]

    assert main([*common[:-1], "APP-404"]) == 2
    assert "APP-404 is not in the plan" in capsys.readouterr().err
