"""Plan checks on a loaded Jira plan (E0-S7-T2; brief §7.4, decision 0011).

Plans are built in code from :class:`~factory.jira.JiraPlan` objects, so each rule is
tested alone. The pack is a synthetic one parsed from text. ``check_jira_plan`` is also
run on the committed fixtures ``ready-pack`` + ``jira/ready-recording`` and
``jira/broken-recording``.
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from factory.checks import (
    STUCK_MISSING_INFO,
    DriftFinding,
    check_jira_plan,
    check_plan,
    codebase_roots,
)
from factory.config import JiraConfig, PlanChecksConfig
from factory.jira import ChecklistItem, Epic, JiraPlan, Story, Task, TestId
from factory.spec import SpecIndex, parse_text

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
READY_PACK = FIXTURES / "ready-pack"
READY_RECORDING = FIXTURES / "jira" / "ready-recording"
BROKEN_RECORDING = FIXTURES / "jira" / "broken-recording"

MANIFEST = """# Manifest

## Target codebase root

```text
src/
tests/
Cargo.toml
```

## Source codebase root

The source is not checked out.
"""
RULES = """# Rules

**BR-01** One.
**BR-02** Two.
**BR-03** Three.
"""
CRITERIA = """# Criteria

| AC | Description | BRs |
|---|---|---|
| AC-001 | First. | BR-01 |
| AC-002 | Second. | BR-01, BR-02 |
| AC-003 | Third. | |
"""

DOCS = [
    parse_text("00-manifest.md", MANIFEST),
    parse_text("01-rules.md", RULES),
    parse_text("02-criteria.md", CRITERIA),
]
INDEX = SpecIndex.from_docs(DOCS)
ROOTS = codebase_roots(DOCS)


def task(key: str, story: str = "P-2", **changes: object) -> Task:
    base = Task(
        key=key,
        id=key.removeprefix("P-"),
        summary=f"Task {key}",
        story_key=story,
        layer="api",
        risk="low",
        files=(f"src/{key.lower()}.rs",),
        ac_ids=("AC-001",),
        br_ids=("BR-01",),
        test_ids=(TestId("AC-001"),),
        depends_on=(),
        checklist=(ChecklistItem("Do it"),),
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def good_tasks() -> list[Task]:
    """A plan that passes: story P-2 has AC-001 and AC-002, story P-5 has AC-003."""
    return [
        task("P-3", test_ids=(TestId("AC-001", "data"),)),
        task(
            "P-4",
            ac_ids=("AC-001", "AC-002"),
            br_ids=("BR-01", "BR-02"),
            test_ids=(TestId("AC-001"), TestId("AC-002")),
            depends_on=("P-3",),
        ),
        task(
            "P-6",
            story="P-5",
            ac_ids=("AC-003",),
            br_ids=("BR-03",),
            test_ids=(TestId("AC-003"),),
        ),
    ]


def plan(tasks: list[Task]) -> JiraPlan:
    stories = {t.story_key for t in tasks} | {"P-2", "P-5"}
    return JiraPlan(
        epics=(Epic("P-1", "1", "Epic"),),
        stories=tuple(Story(s, s, f"Story {s}", "P-1") for s in sorted(stories)),
        tasks=tuple(tasks),
    )


def run(tasks: list[Task], allowed: tuple[str, ...] = ()) -> tuple[list[str], list[str]]:
    result = check_plan(plan(tasks), INDEX, ROOTS, allowed)
    return list(result.problems), [str(f) for f in result.findings]


def replace(tasks: list[Task], key: str, **changes: object) -> list[Task]:
    return [dataclasses.replace(t, **changes) if t.key == key else t for t in tasks]  # type: ignore[arg-type]


# --- passing plans -----------------------------------------------------------------------


def test_good_plan_has_no_problems_or_findings() -> None:
    result = check_plan(plan(good_tasks()), INDEX, ROOTS)
    assert result.problems == ()
    assert result.findings == ()
    assert result.ready


def test_codebase_roots_are_manifest_folders_only() -> None:
    assert ROOTS == ("src/", "tests/")


def test_codebase_roots_ignore_other_documents_and_sections() -> None:
    docs = [
        parse_text("00-manifest.md", "# M\n\n## Layout\n\n```\nlib/\n```\n"),
        parse_text("06-design.md", "# D\n\n## Target codebase root\n\n```\nother/\n```\n"),
    ]
    assert codebase_roots(docs) == ()


def test_codebase_roots_from_migration_source_and_target() -> None:
    text = (
        "# M\n\n## Target codebase root\n\n```\nsrc/\n```\n\n"
        "## Source codebase root\n\n```\n./legacy/\n../escape/\n```\n"
    )
    assert codebase_roots([parse_text("00-manifest.md", text)]) == ("src/", "legacy/")


# --- AC ownership ------------------------------------------------------------------------


def test_ac_in_two_stories_fails() -> None:
    tasks = replace(good_tasks(), "P-6", ac_ids=("AC-003", "AC-001"))
    problems, _ = run(tasks)
    assert "AC-001 belongs to 2 stories (P-2, P-5)" in problems


def test_ac_in_two_tasks_of_one_story_is_fine() -> None:
    problems, _ = run(good_tasks())
    assert not [p for p in problems if "stories" in p]


# --- required task fields ----------------------------------------------------------------


def test_missing_risk_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-6", risk=None))
    assert problems == ["P-6: has no risk (must be low, medium, or high)"]


def test_bad_risk_value_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-6", risk="critical"))
    assert problems == ["P-6: risk 'critical' is not low, medium, or high"]


@pytest.mark.parametrize("layer", [None, ""])
def test_missing_layer_fails(layer: str | None) -> None:
    problems, _ = run(replace(good_tasks(), "P-3", layer=layer))
    assert problems == ["P-3: has no layer"]


def test_more_than_eight_files_fails() -> None:
    files = tuple(f"src/m{i}.rs" for i in range(9))
    problems, _ = run(replace(good_tasks(), "P-3", files=files))
    assert problems == ["P-3: lists 9 files (at most 8)"]


def test_eight_files_is_fine() -> None:
    files = tuple(f"src/m{i}.rs" for i in range(8))
    assert run(replace(good_tasks(), "P-3", files=files)) == ([], [])


def test_no_files_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=()))
    assert problems == ["P-3: lists no files"]


def test_duplicate_file_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=("src/a.rs", "src/a.rs")))
    assert problems == ["P-3: lists file 'src/a.rs' more than once"]


def test_no_test_ids_fails() -> None:
    tasks = replace(good_tasks(), "P-3", test_ids=())
    problems, _ = run(tasks)
    assert problems == ["P-3: lists no test IDs"]


def test_dependency_on_a_non_task_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-6", depends_on=("P-2",)))
    assert problems == ["P-6: depends on P-2, which is not a task"]


# --- BR IDs (Q12) ------------------------------------------------------------------------


def test_task_missing_a_br_its_acs_cite_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-4", br_ids=("BR-01",)))
    assert problems == [
        "P-4: BR IDs miss BR-02, which its ACs cite in the pack",
        "BR-02 is cited by no task",
    ]


def test_empty_br_ids_allowed_when_acs_cite_none() -> None:
    tasks = [
        *good_tasks(),
        task(
            "P-7", story="P-5", ac_ids=("AC-003",), br_ids=(), test_ids=(TestId("AC-003", "cli"),)
        ),
    ]
    assert run(tasks) == ([], [])


def test_extra_br_enforced_directly_is_allowed() -> None:
    assert run(replace(good_tasks(), "P-3", br_ids=("BR-01", "BR-03"))) == ([], [])


def test_pack_br_cited_by_no_task_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-6", br_ids=()))
    assert problems == ["BR-03 is cited by no task"]


# --- test IDs (Q10) ----------------------------------------------------------------------


def test_test_id_for_another_ac_fails() -> None:
    tasks = replace(good_tasks(), "P-3", test_ids=(TestId("AC-001", "data"), TestId("AC-003")))
    problems, _ = run(tasks)
    assert problems == ["P-3: test ID @AC-003 does not tag one of the task's ACs"]


def test_story_ac_without_plain_tag_fails() -> None:
    tasks = replace(good_tasks(), "P-4", test_ids=(TestId("AC-001", "api"), TestId("AC-002")))
    problems, _ = run(tasks)
    assert problems == ["P-2: no task in the story lists the plain tag @AC-001"]


def test_plain_tag_in_another_story_does_not_count() -> None:
    tasks = [
        task("P-3", test_ids=(TestId("AC-001", "data"),)),
        task(
            "P-4",
            story="P-5",
            ac_ids=("AC-002",),
            br_ids=("BR-01", "BR-02"),
            test_ids=(TestId("AC-002"),),
        ),
        task(
            "P-6", story="P-5", ac_ids=("AC-003",), br_ids=("BR-03",), test_ids=(TestId("AC-003"),)
        ),
    ]
    problems, _ = run(tasks)
    assert problems == ["P-2: no task in the story lists the plain tag @AC-001"]


# --- files (Q11) -------------------------------------------------------------------------


def test_file_outside_code_structure_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=("lib/x.rs",)))
    assert problems == [
        "P-3: file lib/x.rs is outside the pack's codebase roots (src/, tests/) "
        "and matches no plan_checks.allowed_root_files glob"
    ]


def test_root_file_listed_in_manifest_still_needs_the_allow_list() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=("Cargo.toml",)))
    assert len(problems) == 1 and "Cargo.toml is outside" in problems[0]


def test_allowed_root_files_globs_match_per_path_part() -> None:
    allowed = ("Cargo.toml", ".github/workflows/*.yml")
    files = ("Cargo.toml", ".github/workflows/ci.yml", "src/main.rs")
    assert run(replace(good_tasks(), "P-3", files=files), allowed) == ([], [])
    problems, _ = run(replace(good_tasks(), "P-3", files=(".github/workflows/a/b.yml",)), allowed)
    assert len(problems) == 1 and "outside" in problems[0]


def test_file_under_test_folder_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=("tests/cli.rs",)))
    assert problems == ["P-3: file tests/cli.rs is under a test folder, which the test writer owns"]


@pytest.mark.parametrize("path", ["../src/x.rs", "/src/x.rs", "src\\x.rs", "src//x.rs", "C:x"])
def test_unsafe_file_path_fails(path: str) -> None:
    problems, _ = run(replace(good_tasks(), "P-3", files=(path,)))
    assert problems == [f"P-3: file {path!r} is not a relative path inside the codebase"]


def test_pack_with_no_codebase_root_fails() -> None:
    result = check_plan(plan(good_tasks()), INDEX, (), ("src/*",))
    assert "00-manifest.md declares no codebase root folder" in result.problems


# --- dependency cycles -------------------------------------------------------------------


def test_two_task_cycle_fails() -> None:
    problems, _ = run(replace(good_tasks(), "P-3", depends_on=("P-4",)))
    assert problems == ["Dependency cycle: P-3 -> P-4 -> P-3"]


def test_self_dependency_is_a_cycle() -> None:
    problems, _ = run(replace(good_tasks(), "P-6", depends_on=("P-6",)))
    assert problems == ["Dependency cycle: P-6 -> P-6"]


def test_each_separate_cycle_is_reported_once() -> None:
    tasks = replace(good_tasks(), "P-3", depends_on=("P-4",))
    tasks = [
        *tasks,
        task(
            "P-7",
            story="P-5",
            ac_ids=("AC-003",),
            br_ids=(),
            test_ids=(TestId("AC-003", "x"),),
            depends_on=("P-8",),
        ),
        task(
            "P-8",
            story="P-5",
            ac_ids=("AC-003",),
            br_ids=(),
            test_ids=(TestId("AC-003", "y"),),
            depends_on=("P-9",),
        ),
        task(
            "P-9",
            story="P-5",
            ac_ids=("AC-003",),
            br_ids=(),
            test_ids=(TestId("AC-003", "z"),),
            depends_on=("P-7",),
        ),
        task(
            "P-10",
            story="P-5",
            ac_ids=("AC-003",),
            br_ids=(),
            test_ids=(TestId("AC-003", "w"),),
            depends_on=("P-9",),
        ),
    ]
    problems, _ = run(tasks)
    assert problems == [
        "Dependency cycle: P-3 -> P-4 -> P-3",
        "Dependency cycle: P-7 -> P-8 -> P-9 -> P-7",
    ]


def test_diamond_dependencies_are_fine() -> None:
    tasks = [*good_tasks(), task("P-7", depends_on=("P-3", "P-4"))]
    assert run(tasks) == ([], [])


# --- pack drift --------------------------------------------------------------------------


def test_unknown_ac_on_task_is_a_drift_finding_not_a_problem() -> None:
    tasks = replace(
        good_tasks(),
        "P-6",
        ac_ids=("AC-003", "AC-099"),
        test_ids=(TestId("AC-003"), TestId("AC-099")),
    )
    result = check_plan(plan(tasks), INDEX, ROOTS)
    assert result.problems == ()
    assert result.findings == (
        DriftFinding(STUCK_MISSING_INFO, "P-6", "cites AC-099, which the pack does not define"),
    )


def test_unknown_br_on_task_is_a_drift_finding() -> None:
    _, findings = run(replace(good_tasks(), "P-6", br_ids=("BR-03", "BR-77")))
    assert findings == ["STUCK-MISSING-INFO P-6: cites BR-77, which the pack does not define"]


def test_pack_ac_with_no_task_is_a_drift_finding_for_that_ac() -> None:
    tasks = replace(
        good_tasks(), "P-6", ac_ids=("AC-099",), br_ids=("BR-03",), test_ids=(TestId("AC-099"),)
    )
    result = check_plan(plan(tasks), INDEX, ROOTS)
    assert result.problems == ()
    assert [(f.stop_code, f.subject) for f in result.findings] == [
        (STUCK_MISSING_INFO, "P-6"),
        (STUCK_MISSING_INFO, "AC-003"),
    ]
    assert str(result.findings[1]) == "STUCK-MISSING-INFO AC-003: no task in the plan covers it"


def test_every_problem_is_listed_together() -> None:
    tasks = replace(good_tasks(), "P-3", risk=None, files=("lib/x.rs",), depends_on=("P-4",))
    tasks = replace(tasks, "P-6", ac_ids=("AC-003", "AC-001"))
    problems, _ = run(tasks)
    assert len(problems) == 6
    assert "P-6: BR IDs miss BR-01, which its ACs cite in the pack" in problems
    assert any("has no risk" in p for p in problems)
    assert any("lib/x.rs is outside" in p for p in problems)
    assert any("AC-001 belongs to 2 stories" in p for p in problems)
    assert any("Dependency cycle" in p for p in problems)
    assert any("plain tag @AC-001" in p for p in problems)


# --- check_jira_plan on the fixtures -----------------------------------------------------


def jira_config(recording_dir: Path) -> JiraConfig:
    return JiraConfig.model_validate(
        {
            "mode": "file",
            "recording_dir": recording_dir,
            "project_key": "PROJ",
            "custom_fields": {
                "layer": "Factory layer",
                "risk": "Factory risk",
                "files": "Factory files",
                "ac_ids": "Acceptance criteria",
                "br_ids": "Business rules",
                "test_ids": "Factory test IDs",
            },
        }
    )


def test_ready_recording_passes_on_ready_pack() -> None:
    result = check_jira_plan(READY_PACK, jira_config(READY_RECORDING), PlanChecksConfig())
    assert result.problems == ()
    assert result.findings == ()


def test_broken_recording_lists_each_fault() -> None:
    result = check_jira_plan(READY_PACK, jira_config(BROKEN_RECORDING), PlanChecksConfig())
    assert result.problems == (
        "PROJ-3: lists 9 files (at most 8)",
        "PROJ-3: file lib/extra.py is outside the pack's codebase roots (src/, tests/) "
        "and matches no plan_checks.allowed_root_files glob",
        "PROJ-6: has no risk (must be low, medium, or high)",
        "AC-001 belongs to 2 stories (PROJ-2, PROJ-5)",
        "PROJ-5: no task in the story lists the plain tag @AC-001",
        "Dependency cycle: PROJ-3 -> PROJ-4 -> PROJ-3",
    )


def test_loader_errors_become_problems(tmp_path: Path) -> None:
    result = check_jira_plan(READY_PACK, jira_config(tmp_path / "none"), PlanChecksConfig())
    assert len(result.problems) == 1
    assert result.problems[0].startswith("Jira plan: No recording.json in ")
    assert result.findings == ()


def test_unindexable_pack_is_a_problem(tmp_path: Path) -> None:
    pack = tmp_path / "pack"
    shutil.copytree(READY_PACK / "build-input", pack / "build-input")
    criteria = pack / "build-input" / "02-acceptance-criteria.md"
    criteria.write_text(
        criteria.read_text(encoding="utf-8") + "| AC-004 | x | BR-09 |\n", encoding="utf-8"
    )
    result = check_jira_plan(pack, jira_config(READY_RECORDING), PlanChecksConfig())
    assert result.problems[0] == (
        "Cannot index the pack for the plan checks: BR-09 is cited by AC-004 "
        "(02-acceptance-criteria.md:8) but is not defined"
    )
    assert all(p.startswith("Cannot index the pack") for p in result.problems)
