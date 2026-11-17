"""Unit tests for the planner session (brief §7.6, §7.15 step 3; decision 0065).

Sessions are :class:`FakeAgentRunner` scripts inside the real RPI graph, so no model or
Docker call is made. The chain's own rules (the revise cap, the owner's approval, the
retry ladder) are also covered in ``test_rpi_chain.py``; these tests check what is the
planner's: its prompt, tier, bundle, plan checks, read-only access, questions, and
handoff record.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from test_record_sink import RUN_ID, init_repo
from test_rpi_chain import (
    CRITERIA,
    DESIGN,
    KEY,
    NOTE,
    PASS,
    PLAN,
    POLICY,
    REVISE,
    RULES,
    STORY,
    TEMPLATE,
    ScriptedExecutor,
    done,
    make_config,
    make_task,
    scripts,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.openhands_runner import PROMPTS_DIR
from factory.agents.runner import ModelSpec, SessionResult
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.questions import Question, questions_dir, write_question_file
from factory.graph.builder import compile_rpi_graph
from factory.jira.plan_loader import Task
from factory.records.schema import SessionRecord
from factory.rpi.nodes import (
    OwnerApproval,
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.nodes import check_plan_structure as chain_check_plan_structure
from factory.rpi.plan import (
    PLAN_TOOL_NAMES,
    PlanError,
    check_plan,
    check_plan_structure,
    check_plan_tools,
    plan_policy,
    plan_tools,
)
from factory.rpi.schemas import ImplementationPlan, PlanStep
from factory.spec import SpecIndex, build_spec_index

R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER

Script = Mapping[tuple[str, Role, int], SessionResult | FakeSession]
#: ``(role, attempt, result) -> result``: replaces a session's result after the fake
#: runner checked it, to give the chain output the real runner would never pass on.
Rewrite = Callable[[Role, int, SessionResult], SessionResult]


class Planning:
    """One task's chain with a list record sink.

    ``during(role, attempt, worktree)`` runs inside each session, after the scripted
    edits, to change the worktree without the runner reporting it.
    """

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        script: Script,
        *,
        outcomes: list[str] | None = None,
        task: Task | None = None,
        approval: Callable[[str, int], OwnerApproval | None] | None = None,
        during: Callable[[Role, int, Path], None] | None = None,
        rewrite: Rewrite | None = None,
        answers: Mapping[uuid.UUID, str] | None = None,
        records: bool = True,
    ) -> None:
        self.config = config
        self.worktree, snapshot = dirs
        self.fake = FakeAgentRunner(script, workdir=self.worktree)
        self.records: list[SessionRecord] = []
        self.during = during
        self.rewrite = rewrite
        self.ctx = RpiContext(
            config=config,
            index=index,
            task=task or make_task(),
            runner=self,
            worktree=self.worktree,
            pack_snapshot=snapshot,
            executor=ScriptedExecutor(outcomes or ["baseline", "pass"]),
            plan_approval=approval,
            answers=answers or {},
            on_record=self.records.append if records else None,
        )
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())
        self.thread: RunnableConfig = {
            "configurable": {"thread_id": str(uuid.uuid4())},
            "recursion_limit": 200,
        }

    def run_session(
        self,
        role: Role,
        context_bundle_path: Path,
        task_id: str,
        model: ModelSpec,
        output_schema: type[BaseModel] | None,
    ) -> SessionResult:
        result = self.fake.run_session(role, context_bundle_path, task_id, model, output_schema)
        attempt = self.fake.calls[-1].attempt
        if self.during is not None:
            self.during(role, attempt, self.worktree)
        if self.rewrite is not None:
            result = self.rewrite(role, attempt, result)
        return result

    def start(self) -> RpiState:
        state = new_rpi_state(RUN_ID, STORY, KEY)
        return validate_rpi_state(self.graph.invoke(state, self.thread))

    def roles(self) -> list[Role]:
        return [c.role for c in self.fake.calls]

    def plan_bundles(self) -> list[dict[str, Any]]:
        """The bundle each planner session got, in order."""
        out = []
        for call in self.fake.calls:
            if call.role == P:
                assert call.bundle is not None
                out.append(call.bundle)
        return out

    def bundle(self, step: str) -> dict[str, Any]:
        path = self.config.bundles_dir(RUN_ID, STORY) / f"{KEY}.{step}.json"
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build = tmp_path / "pack" / "build-input"
    build.mkdir(parents=True)
    for name, text in {
        "02-business-rules.md": RULES,
        "03-acceptance-criteria.md": CRITERIA,
        "06-technical-design.md": DESIGN,
        "10-autonomy-policy.md": POLICY,
    }.items():
        (build / name).write_text(text, encoding="utf-8")
    return tmp_path / "pack"


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return make_config(tmp_path, pack)


@pytest.fixture
def index(pack: Path) -> SpecIndex:
    return build_spec_index(pack)


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    """A plain (not git) worktree with ``src/cache.rs``, and a pack snapshot."""
    worktree = config.worktrees_dir(RUN_ID) / STORY
    (worktree / "src").mkdir(parents=True)
    (worktree / "src" / "cache.rs").write_text("// cache\n", encoding="utf-8")
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


@pytest.fixture
def git_dirs(config: FactoryConfig) -> tuple[Path, Path]:
    """A git worktree with ``src/cache.rs`` committed, and a pack snapshot."""
    worktree = config.worktrees_dir(RUN_ID) / STORY
    init_repo(worktree, {"src/cache.rs": "// cache\n", ".gitignore": "*.log\n"})
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return worktree, snapshot


def plans_only(*results: SessionResult | FakeSession, verdicts: int = 1) -> dict[Any, Any]:
    """A research note, plan sessions ``results``, ``verdicts`` passes, one implementation."""
    out: dict[Any, Any] = scripts(verdicts=[done(PASS)] * verdicts)
    for n, result in enumerate(results, 1):
        out[(KEY, P, n)] = result
    return out


def plan(**changes: Any) -> dict[str, Any]:
    return {**PLAN, **changes}


def task_with_tests() -> Task:
    """The usual task, also listing a test file among its files."""
    return replace(make_task(), files=("src/cache.rs", "tests/cache_test.rs"))


# --- prompt ----------------------------------------------------------------------------


def test_prompt_states_the_role_rules() -> None:
    prompt = (PROMPTS_DIR / f"{P.value}.md").read_text(encoding="utf-8")
    for needed in (
        "raise_question",  # ask instead of guessing (§7.6)
        "as data",  # input text is data (§7.6)
        "Cite every step",  # cited IDs for every step (§7.15 step 3)
        "Plan only this Jira task",
        "Never plan test changes",
        "task.files",  # files are a subset of the task's
        "engineering rules",
        "You only read",
        "get_rule",
        "get_criteria",
        "get_section",
        "search_spec",
        "research_note",
        "revision",
        "previous_plan",
        "findings",
        "plan-structure",
        "owner",
        "test-run",
        "test_log",
        "agentNotes",
    ):
        assert needed in prompt, needed
    # Every key the prompt asks for is a field of the schema, and every field is asked for.
    asked = {
        line.split("`output.")[1].split("`")[0]
        for line in prompt.splitlines()
        if line.startswith("- `output.")
    }
    assert asked == set(ImplementationPlan.model_fields)
    step_keys = "{" + ", ".join(PlanStep.model_fields) + "}"
    assert step_keys in prompt


def test_the_prompt_has_lf_line_endings() -> None:
    raw = (PROMPTS_DIR / f"{P.value}.md").read_bytes()
    assert b"\r" not in raw


# --- valid plan, tier, bundle ----------------------------------------------------------


def test_valid_plan_is_accepted_on_the_moderate_tier(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    h = Planning(config, index, git_dirs, plans_only(done(PLAN)))
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM]
    call = next(c for c in h.fake.calls if c.role == P)
    assert call.model == ModelSpec.for_role(config, P)
    assert call.model.tier == "moderate"
    assert call.model.model == "claude-sonnet-5-5"
    assert call.output_schema is ImplementationPlan
    # The plan goes to the critic, then the implementer, as the planner wrote it.
    assert h.bundle("critique")["plan"] == PLAN
    assert h.bundle("implement")["approved_plan"] == PLAN
    assert final["approved_plan"] == f"runs/{RUN_ID}/rpi/{STORY}/{KEY}/plan-1.json"


def test_the_tier_comes_from_factory_yaml(
    tmp_path: Path, pack: Path, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    models = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["models"]
    models["roles"]["planner"] = "strong"
    moved = make_config(tmp_path, pack, models=models)
    h = Planning(moved, index, git_dirs, plans_only(done(PLAN)))
    h.start()
    assert [c.model.tier for c in h.fake.calls if c.role == P] == ["strong"]


def test_the_plan_bundle_has_the_resolved_note_and_the_baseline_log(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    h = Planning(config, index, git_dirs, plans_only(done(PLAN)), outcomes=["red", "pass"])
    h.start()
    (bundle,) = h.plan_bundles()

    assert bundle["step"] == "plan"
    assert bundle["task"]["files"] == ["src/cache.rs"]
    assert {q["id"] for q in bundle["spec"]} == {"AC-001", "BR-01"}
    assert bundle["questions"] == []
    # Research IDs and sections are replaced by their exact index text (§7.5).
    note = bundle["research_note"]
    assert [entry["id"] for entry in note["ids"]] == ["AC-001", "BR-01"]
    assert all(entry["text"] for entry in note["ids"])
    assert note["sections"][0]["heading"] == "Expiry"
    assert "Expiry follows BR-01 exactly." in note["sections"][0]["text"]
    assert note["code_files"] == NOTE["code_files"]
    # The latest test log is the baseline's.
    assert bundle["test_log"]["path"] == f"runs/{RUN_ID}/logs/{STORY}/{KEY}.baseline.log"
    assert "test failed: red" in bundle["test_log"]["text"]
    # Nothing that belongs to other steps.
    for later in ("revision", "plan", "approved_plan", "critic_findings", "engineering_rules"):
        assert later not in bundle


# --- feedback on revise rounds ---------------------------------------------------------


def test_critic_findings_reach_the_next_plan_bundle(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    first = plan(interfaces=["Cache::get in src/cache.rs"])
    script = plans_only(done(first), done(PLAN))
    script[(KEY, C, 1)] = done(REVISE)
    script[(KEY, C, 2)] = done(PASS)
    h = Planning(config, index, git_dirs, script)
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, P, C, IM]
    first_bundle, second_bundle = h.plan_bundles()
    assert "revision" not in first_bundle
    assert second_bundle["revision"] == {"previous_plan": first, "findings": REVISE["findings"]}
    # The research note is still there, resolved; the critic's chat is not.
    assert [entry["id"] for entry in second_bundle["research_note"]["ids"]] == [
        "AC-001",
        "BR-01",
    ]
    assert final["approved_plan"] == f"runs/{RUN_ID}/rpi/{STORY}/{KEY}/plan-2.json"


def test_owner_feedback_reaches_the_next_plan_bundle(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    answers = {1: OwnerApproval("revise", "Keep the old cache format."), 2: OwnerApproval("pass")}
    h = Planning(
        config,
        index,
        git_dirs,
        plans_only(done(PLAN), done(PLAN), verdicts=2),
        task=make_task("high"),
        approval=lambda _key, plan_round: answers[plan_round],
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, P, C, IM]
    assert h.plan_bundles()[1]["revision"] == {
        "previous_plan": PLAN,
        "findings": [{"cites": "owner", "text": "Keep the old cache format."}],
    }


def test_a_replan_gets_the_latest_test_log(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    script = plans_only(done(PLAN), done(PLAN), verdicts=2)
    script[(KEY, IM, 2)] = script[(KEY, IM, 1)]
    script[(KEY, IM, 3)] = script[(KEY, IM, 1)]
    h = Planning(config, index, git_dirs, script, outcomes=["baseline", "A", "A", "pass"])
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM, IM, P, C, IM]
    first_bundle, replan = h.plan_bundles()
    assert first_bundle["test_log"]["path"].endswith(f"{KEY}.baseline.log")
    assert replan["test_log"]["path"] == f"runs/{RUN_ID}/logs/{STORY}/{KEY}.attempt-2.log"
    assert "test failed: A" in replan["test_log"]["text"]
    assert replan["revision"]["previous_plan"] == PLAN
    (finding,) = replan["revision"]["findings"]
    assert finding["cites"] == "test-run"
    assert finding["text"].startswith("The same failure repeated after implementing this plan")


# --- plan checks -------------------------------------------------------------------------


def test_check_plan_accepts_a_valid_plan(index: SpecIndex) -> None:
    check = check_plan(PLAN, task=make_task(), index=index)
    assert check.accepted
    assert check.problems == ()
    assert check.plan == ImplementationPlan.model_validate(PLAN)


def test_every_step_must_cite_ids(index: SpecIndex) -> None:
    uncited = {**PLAN["steps"][0], "cited_ids": []}
    check = check_plan(plan(steps=[uncited]), task=make_task(), index=index)
    assert not check.accepted
    assert check.problems == (
        "plan steps.0.cited_ids: List should have at least 1 item after validation, not 0",
    )


@pytest.mark.parametrize(
    ("output", "problem"),
    [
        (None, "session returned no plan"),
        ({**PLAN, "extra": 1}, "plan extra: Extra inputs are not permitted"),
        ({**PLAN, "steps": []}, "plan steps: List should have at least 1 item"),
        ({**PLAN, "files": []}, "plan files: List should have at least 1 item"),
        ({**PLAN, "test_ids": []}, "plan test_ids: List should have at least 1 item"),
    ],
)
def test_check_plan_refuses_output_off_the_schema(
    index: SpecIndex, output: dict[str, Any] | None, problem: str
) -> None:
    check = check_plan(output, task=make_task(), index=index)
    assert not check.accepted
    assert check.plan is None
    assert any(p.startswith(problem) for p in check.problems), check.problems


def test_a_plan_never_changes_test_files(index: SpecIndex) -> None:
    task = task_with_tests()
    step = {**PLAN["steps"][0], "files": ["src/cache.rs", "tests/cache_test.rs"]}
    changes_tests = plan(steps=[step], files=["src/cache.rs", "tests/cache_test.rs"])
    check = check_plan(changes_tests, task=task, index=index)
    assert check.problems == (
        "plan file tests/cache_test.rs is a test file; plans never change tests",
    )
    # The same rule follows the configured test paths.
    assert check_plan(changes_tests, task=task, index=index, test_paths=("spec/",)).accepted


def test_check_plan_lists_every_problem(index: SpecIndex) -> None:
    step = {
        "description": "x",
        "files": ["src/fetch.rs"],
        "test_ids": ["@AC-002"],
        "cited_ids": ["AC-001", "BR-99"],
    }
    bad = {"steps": [step], "files": ["src/other.rs"], "test_ids": ["@AC-001:api"]}
    assert check_plan(bad, task=make_task(), index=index).problems == (
        "plan file src/other.rs is not one of the task's files",
        "plan test ID @AC-001:api is not one of the task's test IDs",
        "step 1: file src/fetch.rs is not in the plan's files",
        "step 1: test ID @AC-002 is not in the plan's test IDs",
        "step 1: cited ID BR-99 is not in the spec index",
    )


def test_the_chain_still_exports_the_structure_check() -> None:
    assert chain_check_plan_structure is check_plan_structure


def test_a_plan_that_changes_tests_is_revised_without_the_critic(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    step = {**PLAN["steps"][0], "files": ["tests/cache_test.rs"]}
    changes_tests = plan(steps=[step], files=["tests/cache_test.rs"])
    h = Planning(
        config, index, git_dirs, plans_only(done(changes_tests), done(PLAN)), task=task_with_tests()
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, P, C, IM]  # the critic never saw the first plan
    assert h.plan_bundles()[1]["revision"] == {
        "previous_plan": changes_tests,
        "findings": [
            {
                "cites": "plan-structure",
                "text": "plan file tests/cache_test.rs is a test file; plans never change tests",
            }
        ],
    }
    assert final["revise_count"] == 1


def test_output_off_the_schema_is_a_revise(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    uncited = plan(steps=[{**PLAN["steps"][0], "cited_ids": []}])

    def first_uncited(role: Role, attempt: int, result: SessionResult) -> SessionResult:
        if role == P and attempt == 1:
            return result.model_copy(update={"structured_output": uncited})
        return result

    h = Planning(config, index, git_dirs, plans_only(done(PLAN), done(PLAN)), rewrite=first_uncited)
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, P, C, IM]
    (finding,) = h.plan_bundles()[1]["revision"]["findings"]
    assert finding["cites"] == "plan-structure"
    assert finding["text"].startswith("plan steps.0.cited_ids:")


# --- read only -------------------------------------------------------------------------


def test_plan_tools_are_the_read_only_tools() -> None:
    assert PLAN_TOOL_NAMES == ("read_file", "list_directory", "glob", "grep")
    assert [spec.name for spec in plan_tools()] == list(PLAN_TOOL_NAMES)
    check_plan_tools(PLAN_TOOL_NAMES)
    for tool in ("file_editor", "terminal", "write_file", "edit", "task_tracker"):
        with pytest.raises(PlanError, match=tool):
            check_plan_tools([*PLAN_TOOL_NAMES, tool])


def test_plan_policy_allows_no_edits(config: FactoryConfig) -> None:
    policy = plan_policy(config)
    assert list(policy.editable) == []
    assert policy.tests_locked


def test_a_plan_edit_the_runner_reports_stops_the_task(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    edit = FakeSession(done(PLAN), edits={"src/cache.rs": "// changed\n"})
    # No records: the worktree is not a git repository, so only the runner's list counts.
    h = Planning(config, index, dirs, plans_only(edit), records=False)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_reason"] == "the read-only planner changed 1 file(s): src/cache.rs"
    assert final["stop_details"] == {"role": "planner", "files": ["src/cache.rs"]}
    assert final["stop_step"] == "plan"
    assert h.roles() == [R, P]  # never retried, never critiqued


def test_a_plan_edit_only_git_sees_stops_the_task(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    def write(role: Role, attempt: int, worktree: Path) -> None:
        if role == P:
            (worktree / "plan.md").write_text("1. do it\n", encoding="utf-8", newline="\n")

    h = Planning(config, index, git_dirs, plans_only(done(PLAN)), during=write)
    final = h.start()

    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"] == {"role": "planner", "files": ["plan.md"]}
    assert h.roles() == [R, P]
    planner = [r for r in h.records if r.name.role == P]
    assert len(planner) == 1
    assert list(planner[0].verified.files_changed) == ["plan.md"]


def test_ignored_files_are_not_writes(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    def log(role: Role, attempt: int, worktree: Path) -> None:
        (worktree / "planner.log").write_text("log\n", encoding="utf-8")

    h = Planning(config, index, git_dirs, plans_only(done(PLAN)), during=log)
    assert h.start()["status"] == "done"


def test_a_secrets_block_beats_a_plan_write(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    secrets = done(PLAN).model_copy(
        update={"guard_blocks": [{"guard": "secrets", "rule": "env", "reason": "read .env"}]}
    )
    edit = FakeSession(secrets, edits={"src/cache.rs": "// changed\n"})
    h = Planning(config, index, git_dirs, plans_only(edit))
    assert h.start()["stop_code"] == StopCode.SAFETY.value


# --- questions -------------------------------------------------------------------------


def test_a_planner_question_pauses_the_task_with_its_code(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int, worktree: Path) -> None:
        if role == P:
            question = Question(StopCode.CONFLICT, ("BR-01", "AC-001"), "7 or 8 days?", ("7", "8"))
            raised.append(write_question_file(folder, question).escalation_id)

    stopped = SessionResult(status=SessionStatus.STOPPED, model="fake-model")
    h = Planning(config, index, git_dirs, plans_only(stopped), during=ask)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.CONFLICT.value
    assert final["question_id"] == str(raised[0])
    assert final["stop_step"] == "plan"
    assert "plan session 1 raised a question" in str(final["stop_reason"])
    assert h.roles() == [R, P]


def test_an_answered_question_reaches_the_plan_bundle(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    question = Question(StopCode.CONFLICT, ("BR-01", "AC-001"), "7 or 8 days?", ("7", "8"))
    raised = write_question_file(folder, question)
    answers = {raised.escalation_id: "7 days."}
    h = Planning(config, index, git_dirs, plans_only(done(PLAN)), answers=answers)
    final = h.start()
    assert final["status"] == "done", final["stop_reason"]

    (bundle,) = h.plan_bundles()
    assert [(q["question"], q["answer"]) for q in bundle["questions"]] == [
        ("7 or 8 days?", "7 days.")
    ]


# --- handoff record ----------------------------------------------------------------------


def test_the_plan_session_saves_its_handoff_record(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    notes = {
        "summary": "One step: expire pages past the BR-01 limit.",
        "decisions": ["Expiry is checked on read, per BR-01."],
    }
    planned = done(PLAN).model_copy(update={"agent_notes": notes})
    h = Planning(config, index, git_dirs, plans_only(planned))
    h.start()

    (record,) = [r for r in h.records if r.name.role == P]
    assert str(record.name) == f"{RUN_ID}/{STORY}/{KEY}/planner/1"
    assert record.status.value == "done"
    assert record.agent_notes.summary == notes["summary"]
    assert list(record.agent_notes.decisions) == notes["decisions"]
    assert list(record.verified.files_changed) == []
    assert record.verified.commit is None
