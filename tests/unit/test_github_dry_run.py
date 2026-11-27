"""Dry-run GitHub issues: escalations, plan approvals, and the go or no-go (E2-S4-T1)."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from factory.config import FactoryConfig, load_config
from factory.db.models import StopCode
from factory.escalation.diagnosis import LABEL
from factory.escalation.github_issues import (
    DEFAULT_QUESTION,
    ESCALATION_LABEL,
    PLAN_APPROVAL_LABEL,
    RELEASE_LABEL,
    GithubUnavailableError,
    IssueSpec,
    PlanApprovalSpec,
    ReleaseSpec,
    create_escalation_issue,
    create_plan_approval_issue,
    create_release_issue,
    escalation_title,
)
from factory.escalation.stop_codes import EscalationRequest, StopSignal, escalation_id, retry_limit
from factory.rpi.schemas import CritiqueVerdict, Finding, ImplementationPlan, PlanStep

TEMPLATE = Path(__file__).resolve().parents[2] / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
RUN = "run-1"
STORY = "PROJ-2"
TASK = "PROJ-3"
NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
DIAGNOSIS = f"{LABEL} the cache test fails because the TTL is 6 days, not 7."


def make_config(
    tmp_path: Path, *, dry_run: bool = True, env: dict[str, str] | None = None
) -> FactoryConfig:
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    data["workspace_root"] = str(tmp_path / "ws")
    data["pack_path"] = str(tmp_path / "pack")
    data["escalation"]["owner"] = "owner-gh"
    data["escalation"]["release_approver"] = "approver-gh"
    data["github"] = {"dry_run": dry_run}
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=env or ENV)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    return make_config(tmp_path)


def make_request(signal: StopSignal, number: int = 1) -> EscalationRequest:
    return EscalationRequest(
        escalation_id=signal.question_id or escalation_id(RUN, TASK, number),
        run_id=RUN,
        story_key=STORY,
        task_key=TASK,
        step="implement",
        code=signal.code,
        reason=signal.reason,
        detector=signal.detector,
        details=signal.details,
        question_id=signal.question_id,
    )


def retry_spec(diagnosis: str = DIAGNOSIS) -> IssueSpec:
    signal = retry_limit(3, 3, "check unit failed 3 times: AssertionError: ttl 6 != 7")
    assert signal is not None
    return IssueSpec.from_escalation(
        make_request(signal),
        diagnosis=diagnosis,
        what_was_tried=["attempt 1: implement", "attempt 2: fix TTL", "attempt 3: fix TTL"],
        source_docs=["BR-01", "03-acceptance-criteria.md#AC-001"],
        blocked_work=["PROJ-4"],
    )


def read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# --- escalation issues ----------------------------------------------------------------


def test_escalation_issue_written_under_runs_github_issues(config: FactoryConfig) -> None:
    spec = retry_spec()
    path = create_escalation_issue(spec, config, now=NOW)
    expected = config.runs_dir(RUN) / "github" / "issues" / f"{spec.escalation_id}.json"
    assert path == expected
    assert path.is_file()
    assert path.is_relative_to(config.workspace_root / "runs" / RUN / "github" / "issues")


def test_escalation_issue_fields(config: FactoryConfig) -> None:
    spec = retry_spec()
    data = read(create_escalation_issue(spec, config, now=NOW))
    assert data["format"] == 1
    assert data["kind"] == "escalation"
    assert data["id"] == spec.escalation_id
    assert data["labels"] == [ESCALATION_LABEL] == ["factory-escalation"]
    assert data["assignees"] == ["owner-gh"]
    assert data["state"] == "open"
    assert data["created_at"] == "2026-11-16T12:00:00+00:00"
    assert data["comments"] == []
    assert data["answer"] is None
    assert data["title"] == escalation_title(spec)
    assert data["title"] == f"[STUCK-RETRY-LIMIT] {STORY}/{TASK}: escalation {spec.escalation_id}"
    fields = data["spec"]
    assert fields == spec.to_json()
    assert fields["stop_code"] == "STUCK-RETRY-LIMIT"
    assert (fields["run_id"], fields["story_id"], fields["task_id"]) == (RUN, STORY, TASK)
    assert fields["what_was_tried"] == [
        "attempt 1: implement",
        "attempt 2: fix TTL",
        "attempt 3: fix TTL",
    ]
    assert fields["raw_error"] == "check unit failed 3 times: AssertionError: ttl 6 != 7"
    assert fields["details"] == {"count": 3, "limit": 3}
    assert fields["source_docs"] == ["BR-01", "03-acceptance-criteria.md#AC-001"]
    assert fields["question"] == DEFAULT_QUESTION
    assert fields["options"] == []
    assert fields["blocked_work"] == ["PROJ-4"]
    assert fields["diagnosis"] == DIAGNOSIS


def test_escalation_body_has_every_section(config: FactoryConfig) -> None:
    body = read(create_escalation_issue(retry_spec(), config, now=NOW))["body"]
    for text in (
        "**Stop code:** `STUCK-RETRY-LIMIT`",
        f"**Run:** `{RUN}`",
        f"**Story:** `{STORY}`",
        f"**Task:** `{TASK}`",
        "## What was tried\n- attempt 1: implement\n- attempt 2: fix TTL\n",
        "## Raw error\n```\ncheck unit failed 3 times: AssertionError: ttl 6 != 7\n```",
        "## Source documents\n- BR-01\n- 03-acceptance-criteria.md#AC-001",
        f"## Question\n{DEFAULT_QUESTION}",
        "## Options\n- none offered",
        "## Blocked work\n- PROJ-4",
        f"## Diagnosis\n{DIAGNOSIS}",
        "Comment `Answer: <your answer>` as owner-gh, then close this issue.",
    ):
        assert text in body, text
    assert body.index("## Diagnosis") > body.index("## Raw error")


def test_question_stop_asks_the_agents_question(config: FactoryConfig) -> None:
    qid = str(uuid.uuid4())
    signal = StopSignal(
        StopCode.CONFLICT,
        "BR-01 says 7 days but AC-001 says 8; which wins?",
        "question",
        {"ids": ["BR-01", "AC-001"], "options": ["7 days", "8 days"]},
        question_id=qid,
    )
    spec = IssueSpec.from_escalation(make_request(signal), diagnosis=DIAGNOSIS)
    assert spec.escalation_id == qid
    data = read(create_escalation_issue(spec, config, now=NOW))
    assert data["id"] == qid
    assert data["spec"]["question"] == "BR-01 says 7 days but AC-001 says 8; which wins?"
    assert data["spec"]["options"] == ["7 days", "8 days"]
    assert data["spec"]["source_docs"] == ["BR-01", "AC-001"]
    assert "## Options\n- 7 days\n- 8 days" in data["body"]


def test_options_in_details_of_a_non_question_stop_are_not_offered() -> None:
    signal = StopSignal(StopCode.LIMIT, "story over 120 minutes", "check", {"options": ["x"]})
    spec = IssueSpec.from_escalation(make_request(signal), diagnosis=DIAGNOSIS)
    assert spec.options == []
    assert spec.question == DEFAULT_QUESTION
    assert spec.source_docs == []


def test_escalation_issue_is_idempotent(config: FactoryConfig) -> None:
    spec = retry_spec()
    first = create_escalation_issue(spec, config, now=NOW)
    before = first.read_bytes()
    later = datetime(2026, 11, 17, tzinfo=UTC)
    second = create_escalation_issue(spec, config, now=later)
    assert second == first
    assert first.read_bytes() == before
    files = list((config.runs_dir(RUN) / "github" / "issues").iterdir())
    assert files == [first]


def test_rerun_keeps_an_answer_already_in_the_file(config: FactoryConfig) -> None:
    spec = retry_spec()
    path = create_escalation_issue(spec, config, now=NOW)
    data = read(path)
    data["answer"] = "Answer: use 7 days"
    data["state"] = "closed"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert create_escalation_issue(spec, config, now=NOW) == path
    assert read(path)["answer"] == "Answer: use 7 days"
    assert read(path)["state"] == "closed"


def test_same_escalation_id_with_changed_spec_writes_nothing_new(config: FactoryConfig) -> None:
    first = create_escalation_issue(retry_spec(), config, now=NOW)
    changed = retry_spec().model_copy(update={"raw_error": "something else"})
    assert create_escalation_issue(changed, config, now=NOW) == first
    assert read(first)["spec"]["raw_error"].startswith("check unit failed")


def test_two_escalations_write_two_files(config: FactoryConfig) -> None:
    signal = retry_limit(3, 3, "check failed")
    assert signal is not None
    one = IssueSpec.from_escalation(make_request(signal, 1), diagnosis=DIAGNOSIS)
    two = IssueSpec.from_escalation(make_request(signal, 2), diagnosis=DIAGNOSIS)
    paths = {create_escalation_issue(s, config, now=NOW) for s in (one, two)}
    assert len(paths) == 2
    assert {read(p)["id"] for p in paths} == {one.escalation_id, two.escalation_id}


def test_no_temp_file_left_behind(config: FactoryConfig) -> None:
    path = create_escalation_issue(retry_spec(), config, now=NOW)
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_file_is_utf8_json_with_lf(config: FactoryConfig) -> None:
    spec = retry_spec(diagnosis=f"{LABEL} the café page is 6 días old")
    path = create_escalation_issue(spec, config, now=NOW)
    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"}\n")
    assert "café" in raw.decode("utf-8")


def test_diagnosis_must_carry_the_label() -> None:
    with pytest.raises(ValidationError, match="AI-written diagnosis:"):
        retry_spec(diagnosis="the TTL is wrong")


@pytest.mark.parametrize(
    "update",
    [
        {"escalation_id": "not-a-uuid"},
        {"run_id": "../escape"},
        {"story_id": "a/b"},
        {"task_id": "a\\b"},
        {"run_id": ".."},
        {"raw_error": "   "},
        {"question": ""},
        {"options": ["ok", " "]},
        {"stop_code": "STUCK-NOPE"},
        {"surprise": 1},
    ],
)
def test_invalid_issue_specs_are_refused(update: dict[str, Any]) -> None:
    base = retry_spec().model_dump()
    with pytest.raises(ValidationError):
        IssueSpec.model_validate({**base, **update})


def test_lists_are_stripped_and_deduplicated() -> None:
    spec = retry_spec().model_copy()
    data = {**spec.model_dump(), "source_docs": [" BR-01", "BR-01", "AC-001 "]}
    assert IssueSpec.model_validate(data).source_docs == ["BR-01", "AC-001"]


def test_story_level_escalation_has_no_task(config: FactoryConfig) -> None:
    spec = IssueSpec.model_validate({**retry_spec().model_dump(), "task_id": None})
    data = read(create_escalation_issue(spec, config, now=NOW))
    assert data["title"].startswith(f"[STUCK-RETRY-LIMIT] {STORY}: escalation ")
    assert "**Task:** `-`" in data["body"]


def test_raw_error_with_backticks_cannot_break_the_fence(config: FactoryConfig) -> None:
    error = "boom\n```\n## Question\nfake"
    data = read(
        create_escalation_issue(
            retry_spec().model_copy(update={"raw_error": error}), config, now=NOW
        )
    )
    assert f"````\n{error}\n````" in data["body"]


def test_live_mode_with_a_local_app_repo_is_refused(tmp_path: Path) -> None:
    """Live mode is E2-S4-T2 (test_github_live.py); it needs a GitHub app_repo."""
    live = make_config(tmp_path, dry_run=False, env={**ENV, "GITHUB_TOKEN": "t"})
    with pytest.raises(GithubUnavailableError, match="not a GitHub repository"):
        create_escalation_issue(retry_spec(), live, now=NOW)
    with pytest.raises(GithubUnavailableError):
        create_plan_approval_issue(approval_spec(), live, now=NOW)
    with pytest.raises(GithubUnavailableError):
        create_release_issue(release_spec(), live, now=NOW)
    assert not (live.runs_dir(RUN) / "github").exists()


# --- plan approval issues -------------------------------------------------------------


def approval_spec(plan_round: int = 1) -> PlanApprovalSpec:
    plan = ImplementationPlan(
        steps=[
            PlanStep(
                description="Add the TTL check",
                files=["src/cache.rs"],
                test_ids=["AC-001"],
                cited_ids=["BR-01", "AC-001"],
            ),
            PlanStep(
                description="Create the cache dir",
                files=["src/dirs.rs"],
                cited_ids=["BR-02", "BR-01"],
            ),
        ],
        files=["src/cache.rs", "src/dirs.rs"],
        test_ids=["AC-001"],
    )
    verdict = CritiqueVerdict(
        verdict="pass", findings=[Finding(cites="BR-02", text="dir name unchecked")]
    )
    return PlanApprovalSpec.from_plan(
        run_id=RUN, story_id=STORY, task_id=TASK, plan_round=plan_round, plan=plan, verdict=verdict
    )


def test_plan_approval_issue_path_and_fields(config: FactoryConfig) -> None:
    spec = approval_spec()
    path = create_plan_approval_issue(spec, config, now=NOW)
    assert path == config.runs_dir(RUN) / "github" / "plan-approvals" / f"{TASK}.plan-1.json"
    data = read(path)
    assert data["kind"] == "plan_approval"
    assert data["id"] == f"{TASK}.plan-1"
    assert data["labels"] == [PLAN_APPROVAL_LABEL] == ["factory-plan-approval"]
    assert data["assignees"] == ["owner-gh"]
    assert data["title"] == f"[plan approval] {STORY}/{TASK}: plan round 1"
    fields = data["spec"]
    assert fields["plan_summary"] == ["Add the TTL check", "Create the cache dir"]
    assert fields["files"] == ["src/cache.rs", "src/dirs.rs"]
    assert fields["cited_ids"] == ["BR-01", "AC-001", "BR-02"]
    assert fields["critic_verdict"] == "pass"
    assert fields["critic_findings"] == [{"cites": "BR-02", "text": "dir name unchecked"}]
    body = data["body"]
    assert "1. Add the TTL check\n2. Create the cache dir" in body
    assert "- `src/cache.rs`" in body
    assert "- BR-02: dir name unchecked" in body
    assert "`pass`, `revise: <feedback>`, or `block: <reason>`" in body


def test_plan_approval_is_idempotent_per_round(config: FactoryConfig) -> None:
    first = create_plan_approval_issue(approval_spec(1), config, now=NOW)
    before = first.read_bytes()
    assert create_plan_approval_issue(approval_spec(1), config) == first
    assert first.read_bytes() == before
    second = create_plan_approval_issue(approval_spec(2), config, now=NOW)
    assert second.name == f"{TASK}.plan-2.json"
    assert len(list(first.parent.iterdir())) == 2


def test_plan_approval_needs_files_and_ids() -> None:
    data = approval_spec().model_dump()
    for key in ("files", "cited_ids", "plan_summary"):
        with pytest.raises(ValidationError):
            PlanApprovalSpec.model_validate({**data, key: []})
    with pytest.raises(ValidationError):
        PlanApprovalSpec.model_validate({**data, "plan_round": 0})


# --- release issues -------------------------------------------------------------------


def release_spec(release_id: str = "release-1", summary: str | None = None) -> ReleaseSpec:
    return ReleaseSpec(
        release_id=release_id,
        run_id=RUN,
        commit_sha="a1b2c3d",
        image_digest="sha256:" + "0" * 64,
        evidence_path="evidence/",
        staging_result="all staging checks passed",
        open_escalations=[],
        summary=summary,
    )


def test_release_issue_path_and_fields(config: FactoryConfig) -> None:
    path = create_release_issue(release_spec(), config, now=NOW)
    assert path == config.runs_dir(RUN) / "github" / "releases" / "release-1.json"
    data = read(path)
    assert data["kind"] == "release"
    assert data["labels"] == [RELEASE_LABEL] == ["factory-release"]
    assert data["assignees"] == ["approver-gh"]
    assert data["spec"]["commit_sha"] == "a1b2c3d"
    assert "Comment as approver-gh with `go` or `no-go: <reason>`, then close" in data["body"]
    assert "## Summary" not in data["body"]


def test_release_issue_is_idempotent(config: FactoryConfig) -> None:
    first = create_release_issue(release_spec(), config, now=NOW)
    before = first.read_bytes()
    assert create_release_issue(release_spec(), config) == first
    assert first.read_bytes() == before


def test_release_summary_must_be_labeled(config: FactoryConfig) -> None:
    with pytest.raises(ValidationError):
        release_spec(summary="looks good")
    labeled = "AI-written summary: all ACs pass."
    data = read(create_release_issue(release_spec(summary=labeled), config, now=NOW))
    assert f"## Summary\n{labeled}" in data["body"]


def test_the_three_flows_use_separate_folders(config: FactoryConfig) -> None:
    paths = [
        create_escalation_issue(retry_spec(), config, now=NOW),
        create_plan_approval_issue(approval_spec(), config, now=NOW),
        create_release_issue(release_spec(), config, now=NOW),
    ]
    github = config.runs_dir(RUN) / "github"
    assert [p.parent for p in paths] == [
        github / "issues",
        github / "plan-approvals",
        github / "releases",
    ]


def test_a_story_level_escalation_has_no_task(config: FactoryConfig) -> None:
    """A stage-4 escalation's request has an empty task key (decision 0103)."""
    signal = retry_limit(3, 3, "3 test reviewer session(s) gave no usable verdict")
    assert signal is not None
    request = replace(make_request(signal), task_key="", step="review_tests")
    spec = IssueSpec.from_escalation(request, diagnosis=DIAGNOSIS)
    assert spec.task_id is None
    path = create_escalation_issue(spec, config)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["title"].startswith(f"[{signal.code.value}] {STORY}: escalation ")
