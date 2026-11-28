"""Unit tests for factory.spec.bundles (brief §7.5, §7.13, §7.15; decisions 0029, 0030).

The pack is synthetic, written to ``tmp_path``: business rules, acceptance criteria, a
technical design with nested sections, an autonomy policy with a "Rules" section, and a
``holdout/`` file whose marker text must never reach a bundle. The config is
``factory.yaml.example`` with ``workspace_root``, ``pack_path``, and ``bundles`` set.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest
import yaml

from factory.config import ConfigError, FactoryConfig, load_config
from factory.db.models import StopCode
from factory.escalation.questions import Question, questions_dir, write_question_file
from factory.jira.plan_loader import ChecklistItem, Task, TestId
from factory.spec import SpecIndex, build_spec_index
from factory.spec.bundles import (
    BUNDLE_SCHEMA,
    LOG_SECTION_TAIL,
    BundleBuilder,
    BundleError,
    BundleSpec,
    Step,
    ordered_bundle,
    trim_test_log,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
STORY = "PROJ-2"
TASK = "PROJ-3"

RULES = """# 02 Business Rules

**BR-01** Pages are cached for 7 days.
A stale page is refreshed on the next lookup.

**BR-02** The cache lives under the user's cache directory.

**BR-03** A failed download leaves the cache unchanged.
"""

CRITERIA = """# 03 Acceptance Criteria

| ID | Criterion | Rules |
|---|---|---|
| AC-001 | A page cached 8 days ago is downloaded again. | BR-01 |
| AC-002 | The cache is created under the cache directory. | BR-02 |
| AC-003 | A failed download keeps the old page. | BR-03 |
"""

DESIGN = """# 06 Technical Design

The target is a command-line client.

## Module layout

Each module has one job.

### `src/cache.rs`
Reads and writes cached pages. Uses the clock for expiry.

### `src/fetch.rs`
Downloads pages over HTTPS.

## Expiry

Expiry follows BR-01 exactly.

### Clock
The clock is injected so tests can move time.

## Code structure

All code lives under `src/`; tests under `tests/`.
"""

POLICY = """# 10 Autonomy Policy

## Rules

1. Never read `holdout/`.
2. Never commit secrets.

## Limits

Stop after three retries.
"""

HOLDOUT_MARKER = "HS-01 SECRET-HOLDOUT-SCENARIO"


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    root = tmp_path / "pack"
    build = root / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": RULES,
        "03-acceptance-criteria.md": CRITERIA,
        "06-technical-design.md": DESIGN,
        "10-autonomy-policy.md": POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    (root / "holdout").mkdir()
    (root / "holdout" / "hidden-scenarios.md").write_text(HOLDOUT_MARKER, encoding="utf-8")
    return root


def _config(tmp_path: Path, pack: Path, bundles: dict[str, Any] | None = None) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(pack)
    data["bundles"] = (
        bundles
        if bundles is not None
        else {
            "design_docs": ["06-technical-design.md"],
            "engineering_rules": [
                "10-autonomy-policy.md#Rules",
                "06-technical-design.md#Code structure",
            ],
        }
    )
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return _config(tmp_path, pack)


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


@pytest.fixture
def builder(config: FactoryConfig, index: SpecIndex) -> BundleBuilder:
    return BundleBuilder(config, index, RUN)


def _spec(**changes: Any) -> BundleSpec:
    values: dict[str, Any] = {
        "jira_key": TASK,
        "story_key": STORY,
        "goal": "Cache pages with expiry",
        "subtasks": ["Write the cache module", "Expire after 7 days"],
        "done_criteria": ["@AC-001"],
        "linked_ids": ["AC-001", "BR-01"],
        "files": ["src/cache.rs"],
        "dependency_task_ids": ["PROJ-1"],
    }
    values.update(changes)
    return BundleSpec(**values)


def _load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


NOTE: dict[str, Any] = {
    "summary": "RESEARCH-SESSION-NOTE: cache module needs a clock.",
    "ids": ["BR-02", "AC-001", "BR-02"],
    "sections": [{"file": "06-technical-design.md", "heading": "  Code   structure "}],
    "risks": ["clock drift"],
}
PLAN = {"steps": [{"text": "Add src/cache.rs", "ids": ["AC-001"]}], "files": ["src/cache.rs"]}


def _all_bundles(builder: BundleBuilder, spec: BundleSpec) -> dict[Step, Path]:
    return {
        Step.RESEARCH: builder.research(spec),
        Step.PLAN: builder.plan(spec, NOTE),
        Step.CRITIQUE: builder.critique(spec, PLAN),
        Step.IMPLEMENT: builder.implement(spec, PLAN, [{"id": "AC-001", "text": "ok"}]),
    }


# --- linked IDs ---------------------------------------------------------------------


def test_linked_ids_quoted_verbatim_and_others_absent(
    builder: BundleBuilder, index: SpecIndex
) -> None:
    for step, path in _all_bundles(builder, _spec()).items():
        bundle = _load(path)
        raw = path.read_text(encoding="utf-8")
        quotes = {q["id"]: q for q in bundle["spec"]}
        assert list(quotes) == ["AC-001", "BR-01"], step
        for ident in ("AC-001", "BR-01"):
            entry = index.get_by_id(ident)
            assert quotes[ident]["text"] == entry.text
            assert quotes[ident]["file"] == entry.file
        unlinked = ["AC-002", "AC-003", "BR-03"]
        if step is not Step.PLAN:  # the plan's research note cites BR-02
            unlinked.append("BR-02")
        for ident in unlinked:
            assert index.get_by_id(ident).text not in bundle_text(bundle), (step, ident)
        assert HOLDOUT_MARKER not in raw


def bundle_text(bundle: dict[str, Any]) -> str:
    return json.dumps(bundle, ensure_ascii=False)


def test_unknown_linked_ids_all_reported(builder: BundleBuilder) -> None:
    with pytest.raises(BundleError) as caught:
        builder.research(_spec(linked_ids=["AC-001", "AC-999", "BR-99"]))
    assert len(caught.value.problems) == 2
    assert "AC-999" in caught.value.problems[0]
    assert "BR-99" in caught.value.problems[1]


def test_task_block(builder: BundleBuilder) -> None:
    task = _load(builder.research(_spec()))["task"]
    assert task == {
        "key": TASK,
        "story_key": STORY,
        "goal": "Cache pages with expiry",
        "subtasks": ["Write the cache module", "Expire after 7 days"],
        "done_criteria": ["@AC-001"],
        "files": ["src/cache.rs"],
        "dependency_task_ids": ["PROJ-1"],
    }


def test_from_task() -> None:
    task = Task(
        key="PROJ-3",
        id="10003",
        summary="Cache pages",
        story_key="PROJ-2",
        layer="domain",
        risk="low",
        files=("src/cache.rs",),
        ac_ids=("AC-001", "AC-002"),
        br_ids=("BR-01", "BR-02"),
        test_ids=(TestId("AC-001", "unit"), TestId("AC-002")),
        depends_on=("PROJ-1",),
        checklist=(ChecklistItem("Write it"), ChecklistItem("Test it")),
    )
    spec = BundleSpec.from_task(task, handoff_records=[{"session": "x"}])
    assert spec.jira_key == "PROJ-3" and spec.story_key == "PROJ-2"
    assert spec.goal == "Cache pages"
    assert spec.subtasks == ("Write it", "Test it")
    assert spec.done_criteria == ("@AC-001:unit", "@AC-002")
    assert spec.linked_ids == ("AC-001", "AC-002", "BR-01", "BR-02")
    assert spec.files == ("src/cache.rs",)
    assert spec.dependency_task_ids == ("PROJ-1",)
    assert spec.handoff_records == ({"session": "x"},)


# --- design sections ----------------------------------------------------------------


def test_design_sections_naming_task_files_or_ids(builder: BundleBuilder, index: SpecIndex) -> None:
    sections = _load(builder.research(_spec()))["design_sections"]
    headings = [s["heading"] for s in sections]
    # `src/cache.rs` names the task file; "Expiry" names BR-01 and is quoted with its
    # "Clock" subsection, which is not quoted again. Parents that only contain a match
    # (the document, "Module layout") and unrelated sections are left out.
    assert headings == ["`src/cache.rs`", "Expiry"]
    for section in sections:
        assert section["file"] == "06-technical-design.md"
        assert section["text"] == index.get_section(section["file"], section["heading"])
    assert "The clock is injected" in sections[1]["text"]
    assert "Downloads pages over HTTPS" not in bundle_text({"s": sections})


def test_design_sections_need_a_whole_path_match(builder: BundleBuilder) -> None:
    sections = _load(builder.research(_spec(files=["cache.rs"], linked_ids=["AC-002"])))
    assert sections["design_sections"] == []


def test_no_design_docs_configured(tmp_path: Path, pack: Path, index: SpecIndex) -> None:
    config = _config(tmp_path, pack, {})
    bundle = _load(BundleBuilder(config, index, RUN).research(_spec()))
    assert bundle["design_sections"] == []


def test_unknown_design_doc_is_an_error(tmp_path: Path, pack: Path, index: SpecIndex) -> None:
    config = _config(tmp_path, pack, {"design_docs": ["16-backend-design.md"]})
    with pytest.raises(BundleError, match=re.escape("16-backend-design.md has no sections")):
        BundleBuilder(config, index, RUN).research(_spec())


# --- step bundles -------------------------------------------------------------------


def test_research_bundle_is_the_base_plus_questions(builder: BundleBuilder) -> None:
    spec = _spec()
    bundle = _load(builder.research(spec))
    base = builder.base(spec)
    assert bundle["schema"] == BUNDLE_SCHEMA and bundle["step"] == "research"
    assert {k: v for k, v in bundle.items() if k not in {"step", "questions"}} == base
    assert bundle["questions"] == []


def test_plan_bundle_resolves_cited_ids_and_sections(
    builder: BundleBuilder, index: SpecIndex
) -> None:
    note = _load(builder.plan(_spec(), NOTE))["research_note"]
    assert note["summary"] == NOTE["summary"]
    assert note["risks"] == ["clock drift"]
    assert note["ids"] == [
        {
            "id": "BR-02",
            "file": "02-business-rules.md",
            "heading": "02 Business Rules",
            "text": index.get_by_id("BR-02").text,
        },
        {
            "id": "AC-001",
            "file": "03-acceptance-criteria.md",
            "heading": "03 Acceptance Criteria",
            "text": index.get_by_id("AC-001").text,
        },
    ]
    assert note["sections"] == [
        {
            "file": "06-technical-design.md",
            "heading": "Code structure",
            "text": index.get_section("06-technical-design.md", "Code structure"),
        }
    ]
    assert NOTE["ids"] == ["BR-02", "AC-001", "BR-02"]  # the caller's note is not changed


@pytest.mark.parametrize(
    ("note", "message"),
    [
        ({"ids": ["BR-77"], "sections": []}, "Unknown spec ID: BR-77"),
        ({"ids": [], "sections": [{"file": "06-technical-design.md", "heading": "Nope"}]}, "Nope"),
        ({"sections": []}, "'ids' must be a list"),
        ({"ids": "AC-001", "sections": []}, "'ids' must be a list"),
        ({"ids": [], "sections": ["Code structure"]}, "'sections' must be a list"),
    ],
)
def test_plan_bundle_rejects_bad_citations(
    builder: BundleBuilder, note: dict[str, Any], message: str
) -> None:
    with pytest.raises(BundleError, match=message):
        builder.plan(_spec(), note)
    assert not builder.bundle_path(_spec(), Step.PLAN).exists()


def test_critique_bundle_has_plan_and_rules_but_no_research_notes(
    builder: BundleBuilder, config: FactoryConfig, index: SpecIndex
) -> None:
    spec = _spec()
    _ask(config, "QUESTION-FROM-RESEARCH: which clock?")
    builder.plan(spec, NOTE)
    path = builder.critique(spec, PLAN)
    bundle = _load(path)
    raw = path.read_text(encoding="utf-8")
    assert bundle["step"] == "critique"
    assert bundle["plan"] == PLAN
    assert bundle["engineering_rules"] == [
        {
            "file": "10-autonomy-policy.md",
            "heading": "Rules",
            "text": index.get_section("10-autonomy-policy.md", "Rules"),
        },
        {
            "file": "06-technical-design.md",
            "heading": "Code structure",
            "text": index.get_section("06-technical-design.md", "Code structure"),
        },
    ]
    assert "research_note" not in bundle and "questions" not in bundle
    assert "RESEARCH-SESSION-NOTE" not in raw
    assert "QUESTION-FROM-RESEARCH" not in raw
    assert "clock drift" not in raw


def test_unknown_engineering_rule_is_an_error(tmp_path: Path, pack: Path, index: SpecIndex) -> None:
    config = _config(tmp_path, pack, {"engineering_rules": ["10-autonomy-policy.md#Style"]})
    with pytest.raises(BundleError, match="Unknown section: 'Style'"):
        BundleBuilder(config, index, RUN).critique(_spec(), PLAN)


def test_implement_bundle_has_plan_and_findings(builder: BundleBuilder) -> None:
    findings = [{"id": "BR-01", "text": "Expiry must use 7 days"}]
    bundle = _load(builder.implement(_spec(), PLAN, findings))
    assert bundle["step"] == "implement"
    assert bundle["approved_plan"] == PLAN
    assert bundle["critic_findings"] == findings
    assert "research_note" not in bundle and "questions" not in bundle
    assert "engineering_rules" not in bundle
    assert _load(builder.implement(_spec(), PLAN))["critic_findings"] == []


def test_non_json_inputs_rejected(builder: BundleBuilder) -> None:
    with pytest.raises(BundleError, match="the plan is not plain JSON"):
        builder.critique(_spec(), {"steps": {1, 2}})
    with pytest.raises(BundleError, match="handoff record 1 is not plain JSON"):
        builder.research(_spec(handoff_records=[{"costUsd": float("nan")}]))


def test_handoff_records_included(builder: BundleBuilder) -> None:
    record = {
        "session": "run-1/PROJ-2/PROJ-1/implementer/1",
        "status": "done",
        "verified": {"commit": "abc123", "tests": [], "filesChanged": ["src/a.py"]},
        "agentNotes": {"summary": "", "decisions": [], "followUps": []},
    }
    bundle = _load(builder.implement(_spec(handoff_records=[record]), PLAN))
    assert bundle["handoff_records"] == [record]


def test_bundle_starts_with_what_the_step_works_from(builder: BundleBuilder) -> None:
    """Decision 0113: the step's own input comes before reference text and logs."""
    plan_keys = list(_load(builder.plan(_spec(), NOTE)))
    assert plan_keys[:5] == ["schema", "step", "run_id", "task", "research_note"]
    assert plan_keys.index("research_note") < plan_keys.index("spec")
    assert plan_keys[-1] == "test_log"
    critique_keys = list(_load(builder.critique(_spec(), PLAN)))
    assert critique_keys.index("plan") < critique_keys.index("design_sections")
    assert ordered_bundle({"zeta": 1, "test_log": None, "task": {}}) == {
        "task": {},
        "test_log": None,
        "zeta": 1,
    }
    assert list(ordered_bundle({"zeta": 1, "test_log": None, "task": {}})) == [
        "task",
        "test_log",
        "zeta",
    ]


def _record(session: str, status: str, **parts: Any) -> dict[str, Any]:
    verified = {"commit": None, "tests": [], "filesChanged": [], "checks": {}, "costUsd": 0.0}
    notes = {"summary": "", "decisions": [], "interfaces": [], "followUps": []}
    return {
        "session": session,
        "status": status,
        "verified": {**verified, **parts.get("verified", {})},
        "agentNotes": {**notes, **parts.get("notes", {})},
    }


def test_empty_handoff_records_left_out(builder: BundleBuilder) -> None:
    """Decision 0113: a record with no notes, commit, or tests hands nothing on."""
    empty = _record("r/S/T/critic/1", "stopped", verified={"filesChanged": ["src/a.py"]})
    noted = _record("r/S/T/critic/2", "done", notes={"followUps": ["check the cache"]})
    committed = _record("r/S/T/implementer/1", "failed", verified={"commit": "abc"})
    tested = _record("r/S/T/implementer/2", "done", verified={"tests": [{"id": "@AC-001"}]})
    spec = _spec(handoff_records=[empty, noted, committed, tested])
    bundle = _load(builder.research(spec))
    assert bundle["handoff_records"] == [noted, committed, tested]
    with pytest.raises(BundleError, match="handoff record 1 is not plain JSON"):
        builder.research(_spec(handoff_records=[{"costUsd": float("nan")}]))


# --- test log -----------------------------------------------------------------------


def test_test_log_included_when_given(builder: BundleBuilder, config: FactoryConfig) -> None:
    log = config.runs_dir(RUN) / "logs" / "PROJ-3.baseline.log"
    log.parent.mkdir(parents=True)
    log.write_text("FAILED @AC-001 expected 7 days\n", encoding="utf-8")
    for path in _all_bundles(builder, _spec(test_log_path=log)).values():
        assert _load(path)["test_log"] == {
            "path": f"runs/{RUN}/logs/PROJ-3.baseline.log",
            "text": "FAILED @AC-001 expected 7 days\n",
        }
    assert _load(builder.research(_spec()))["test_log"] is None


def test_test_log_sections_are_cut(builder: BundleBuilder, config: FactoryConfig) -> None:
    """Decision 0113: passing sections keep their headers, failing ones their tail."""
    warnings = [f"warning: unused variable {n}" for n in range(40)]
    text = "\n".join(
        [
            "# test run",
            "",
            "=== check lint: cargo clippy",
            *warnings,
            "=== check lint: pass (exit 0, 5.0s)",
            "",
            "=== test @AC-001: cargo test ac_001__",
            "error[E0599]: no method named `read_timeout`",
            "  --> src/fetch.rs:12:9",
            *warnings,
            "test ac_001__x ... FAILED",
            "test result: FAILED. 0 passed; 1 failed",
            "=== test @AC-001: fail (exit 101, 6.0s)",
            "",
        ]
    )
    log = config.runs_dir(RUN) / "logs" / "PROJ-3.baseline.log"
    log.parent.mkdir(parents=True)
    log.write_text(text, encoding="utf-8")

    cut = _load(builder.research(_spec(test_log_path=log)))["test_log"]["text"]

    assert cut == trim_test_log(text, LOG_SECTION_TAIL)
    lines = cut.splitlines()
    assert lines[:5] == [
        "# test run",
        "",
        "=== check lint: cargo clippy",
        "[40 output line(s) left out; the check passed]",
        "=== check lint: pass (exit 0, 5.0s)",
    ]
    failing = lines[lines.index("=== test @AC-001: cargo test ac_001__") :]
    assert failing[1:5] == [
        "[error lines from the 14 lines cut below]",
        "error[E0599]: no method named `read_timeout`",
        "  --> src/fetch.rs:12:9",
        "[14 output line(s) left out]",
    ]
    assert failing[-3:] == [
        "test ac_001__x ... FAILED",
        "test result: FAILED. 0 passed; 1 failed",
        "=== test @AC-001: fail (exit 101, 6.0s)",
    ]
    assert len(failing) == 1 + 4 + LOG_SECTION_TAIL + 1
    assert trim_test_log("no sections\n") == "no sections\n"


def test_test_log_outside_workspace_rejected(builder: BundleBuilder, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere.log"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(BundleError, match="outside workspace_root"):
        builder.research(_spec(test_log_path=outside))
    with pytest.raises(BundleError, match="outside workspace_root"):
        builder.research(_spec(test_log_path=tmp_path / "ws" / ".." / "elsewhere.log"))


@pytest.mark.parametrize("folder", ["holdout", "verifier"])
def test_test_log_under_holdout_or_verifier_rejected(
    builder: BundleBuilder, config: FactoryConfig, folder: str
) -> None:
    log = config.workspace_root / folder / "sha" / "results.log"
    log.parent.mkdir(parents=True)
    log.write_text(HOLDOUT_MARKER, encoding="utf-8")
    with pytest.raises(BundleError, match=f"under {folder}/"):
        builder.research(_spec(test_log_path=log))


def test_missing_test_log_rejected(builder: BundleBuilder, config: FactoryConfig) -> None:
    with pytest.raises(BundleError, match="does not exist"):
        builder.research(_spec(test_log_path=config.runs_dir(RUN) / "logs" / "none.log"))


# --- paths and holdout --------------------------------------------------------------


def test_bundle_paths_returned_under_workspace_root(
    builder: BundleBuilder, config: FactoryConfig
) -> None:
    root = config.workspace_root.resolve()
    for step, path in _all_bundles(builder, _spec()).items():
        assert path == config.bundles_dir(RUN, STORY) / f"{TASK}.{step.value}.json"
        assert path == builder.bundle_path(_spec(), step)
        assert path.resolve().is_relative_to(root)
        assert path.is_file()
    assert sorted(p.name for p in config.bundles_dir(RUN, STORY).iterdir()) == [
        "PROJ-3.critique.json",
        "PROJ-3.implement.json",
        "PROJ-3.plan.json",
        "PROJ-3.research.json",
    ]


def _path_fields(value: Any) -> list[str]:
    """Every ``file``/``path`` value and every task file in a bundle."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"file", "path"} and isinstance(item, str):
                found.append(item)
            elif key == "files" and isinstance(item, list):
                found.extend(i for i in item if isinstance(i, str))
            else:
                found.extend(_path_fields(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_path_fields(item))
    return found


def test_holdout_never_referenced_or_read(
    builder: BundleBuilder, config: FactoryConfig, pack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = config.runs_dir(RUN) / "logs" / "t.log"
    log.parent.mkdir(parents=True)
    log.write_text("log", encoding="utf-8")
    _ask(config, "Which clock?")
    opened: list[Path] = []
    real_open = Path.open

    def recording_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        opened.append(self.resolve())
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", recording_open)
    paths = _all_bundles(builder, _spec(test_log_path=log))
    monkeypatch.undo()

    holdouts = [(pack / "holdout").resolve(), config.holdout_dir().resolve()]
    assert opened, "the test log and question file should have been read"
    for path in opened:
        assert not any(path.is_relative_to(h) for h in holdouts), path
    for path in paths.values():
        bundle = _load(path)
        fields = _path_fields(bundle)
        assert "src/cache.rs" in fields and f"runs/{RUN}/logs/t.log" in fields
        for value in fields:
            assert (
                not PurePosixPath(value).is_absolute()
                and not PureWindowsPath(value).drive
                and ".." not in value.split("/")
            ), value
            assert not value.startswith("holdout") and "/holdout/" not in value, value
        assert HOLDOUT_MARKER not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "bad", ["holdout/hidden-scenarios.md", "/etc/passwd", "../outside.rs", "C:/x.rs", "a\\b.rs", ""]
)
def test_unsafe_task_files_rejected(builder: BundleBuilder, bad: str) -> None:
    with pytest.raises(BundleError, match="task file"):
        builder.research(_spec(files=["src/cache.rs", bad]))


@pytest.mark.parametrize(("story", "task"), [("../x", TASK), (STORY, "a/b"), (STORY, "..")])
def test_unsafe_keys_rejected(builder: BundleBuilder, story: str, task: str) -> None:
    with pytest.raises(BundleError, match="not a safe path segment"):
        builder.research(_spec(story_key=story, jira_key=task))


# --- earlier questions (decision 0029) ----------------------------------------------


def _ask(config: FactoryConfig, text: str) -> uuid.UUID:
    directory = questions_dir(config.rpi_dir(RUN, STORY, TASK))
    question = Question(StopCode.MISSING_INFO, ("BR-01",), text, ("7 days", "8 days"))
    return write_question_file(directory, question).escalation_id


def test_earlier_questions_in_research_and_plan(config: FactoryConfig, index: SpecIndex) -> None:
    first = _ask(config, "Which clock?")
    second = _ask(config, "Is the expiry inclusive?")
    first_file = questions_dir(config.rpi_dir(RUN, STORY, TASK)) / f"{first}.json"
    os.utime(first_file, ns=(1_000_000_000, 1_000_000_000))  # make the order certain
    builder = BundleBuilder(config, index, RUN, answers={second: "Inclusive"})
    for path in (builder.research(_spec()), builder.plan(_spec(), NOTE)):
        assert _load(path)["questions"] == [
            {
                "escalation_id": str(first),
                "code": "STUCK-MISSING-INFO",
                "ids": ["BR-01"],
                "question": "Which clock?",
                "options": ["7 days", "8 days"],
                "answer": None,
            },
            {
                "escalation_id": str(second),
                "code": "STUCK-MISSING-INFO",
                "ids": ["BR-01"],
                "question": "Is the expiry inclusive?",
                "options": ["7 days", "8 days"],
                "answer": "Inclusive",
            },
        ]


def test_invalid_question_files_skipped(builder: BundleBuilder, config: FactoryConfig) -> None:
    kept = _ask(config, "Which clock?")
    directory = questions_dir(config.rpi_dir(RUN, STORY, TASK))
    (directory / "not-a-uuid.json").write_text("{}", encoding="utf-8")
    (directory / f"{uuid.uuid4()}.json").write_text("not json", encoding="utf-8")
    (directory / f".{uuid.uuid4()}.json.tmp").write_text("{}", encoding="utf-8")
    tampered = {
        "escalation_id": str(uuid.uuid4()),
        "code": "STUCK-RETRY-LIMIT",
        "ids": [],
        "question": "x",
        "options": [],
    }
    name = tampered["escalation_id"]
    (directory / f"{name}.json").write_text(json.dumps(tampered), encoding="utf-8")
    questions = _load(builder.research(_spec()))["questions"]
    assert [q["escalation_id"] for q in questions] == [str(kept)]


def test_questions_of_other_tasks_not_included(
    builder: BundleBuilder, config: FactoryConfig
) -> None:
    other = questions_dir(config.rpi_dir(RUN, STORY, "PROJ-9"))
    write_question_file(other, Question(StopCode.MISSING_INFO, (), "Other task?", ()))
    assert _load(builder.research(_spec()))["questions"] == []


# --- config -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bundles",
    [
        {"engineering_rules": ["10-autonomy-policy.md"]},
        {"engineering_rules": ["10-autonomy-policy.md#  "]},
        {"engineering_rules": ["../x.md#Rules"]},
        {"design_docs": ["../holdout/hidden-scenarios.md"]},
        {"design_docs": ["/abs/06.md"]},
        {"design_docs": ["sub\\06.md"]},
        {"unknown": []},
    ],
)
def test_bad_bundles_config_rejected(tmp_path: Path, pack: Path, bundles: dict[str, Any]) -> None:
    with pytest.raises(ConfigError):
        _config(tmp_path, pack, bundles)


def test_template_bundles_default_empty() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    assert config.bundles.design_docs == []
    assert config.bundles.engineering_rules == []
