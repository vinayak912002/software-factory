"""Unit tests for the critic session and the critique gate (brief §7.6, §7.15 step 4;
decision 0066).

Sessions are :class:`FakeAgentRunner` scripts inside the real RPI graph, and verdicts go
to a real ``plan_reviews`` table on SQLite through ``database_verdict_sink``, so no model,
Docker, or PostgreSQL call is made. These tests check what is the critic's: its prompt,
tier, bundle, verdict checks, the gate's three verdicts, read-only access, questions, and
handoff record.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from test_plan_session import plans_only
from test_record_sink import RUN_ID, init_repo
from test_rpi_chain import (
    CRITERIA,
    DESIGN,
    KEY,
    PASS,
    PLAN,
    POLICY,
    REVISE,
    RULES,
    STORY,
    TEMPLATE,
    ScriptedExecutor,
    block,
    done,
    make_config,
    make_task,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.openhands_runner import PROMPTS_DIR
from factory.agents.runner import ModelSpec, SessionResult
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import PlanReview, Risk, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import SessionRecord as SessionRecordRow
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.questions import Question, questions_dir, write_question_file
from factory.graph.builder import compile_rpi_graph
from factory.jira.plan_loader import Task
from factory.records.schema import SessionRecord
from factory.records.sink import database_handoff_lookup, database_record_sink
from factory.rpi.critique import (
    CRITIQUE_TOOL_NAMES,
    CritiqueError,
    check_critique,
    check_critique_tools,
    critique_policy,
    critique_tools,
    known_rule_cites,
)
from factory.rpi.nodes import (
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.reviews import database_verdict_sink
from factory.rpi.schemas import CRITIC_BLOCK_CODES, CritiqueVerdict
from factory.spec import SpecIndex, build_spec_index

R, P, C, IM = Role.RESEARCHER, Role.PLANNER, Role.CRITIC, Role.IMPLEMENTER

RULE = "10-autonomy-policy.md#Rules"

Script = Mapping[tuple[str, Role, int], SessionResult | FakeSession]
#: ``(role, attempt, result) -> result``: replaces a session's result after the fake
#: runner checked it, to give the chain output the real runner would never pass on.
Rewrite = Callable[[Role, int, SessionResult], SessionResult]
Review = tuple[int, str, StopCode | None, list[Any]]


class Gate:
    """One task's chain whose verdicts go to ``plan_reviews`` in ``db``.

    ``during(role, attempt, worktree)`` runs inside each session, after the scripted
    edits, to change the worktree without the runner reporting it. With ``save_records``
    the handoff records also go to the database, and bundles get theirs from
    ``database_handoff_lookup``, as in the real factory.
    """

    def __init__(
        self,
        config: FactoryConfig,
        index: SpecIndex,
        dirs: tuple[Path, Path],
        script: Script,
        db: sessionmaker[Session],
        *,
        outcomes: list[str] | None = None,
        task: Task | None = None,
        during: Callable[[Role, int, Path], None] | None = None,
        rewrite: Rewrite | None = None,
        records: bool = True,
        save_records: bool = False,
    ) -> None:
        self.config = config
        self.db = db
        self.worktree, snapshot = dirs
        self.fake = FakeAgentRunner(script, workdir=self.worktree)
        self.records: list[SessionRecord] = []
        self.during = during
        self.rewrite = rewrite
        self.save = database_record_sink(db) if save_records else None
        with db() as session:
            task_id = session.scalars(select(TaskRow.id).where(TaskRow.jira_key == KEY)).one()
        self.ctx = RpiContext(
            config=config,
            index=index,
            task=task or make_task(),
            runner=self,
            worktree=self.worktree,
            pack_snapshot=snapshot,
            executor=ScriptedExecutor(outcomes or ["baseline", "pass"]),
            on_verdict=database_verdict_sink(db, {KEY: task_id}),
            on_record=self.on_record if records else None,
            handoff_lookup=database_handoff_lookup(db) if save_records else None,
        )
        self.graph = compile_rpi_graph(make_rpi_nodes(self.ctx), checkpointer=InMemorySaver())
        self.thread: RunnableConfig = {
            "configurable": {"thread_id": str(uuid.uuid4())},
            "recursion_limit": 200,
        }

    def on_record(self, record: SessionRecord) -> None:
        self.records.append(record)
        if self.save is not None:
            self.save(record)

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

    def bundles(self, role: Role) -> list[dict[str, Any]]:
        """The bundle each session of ``role`` got, in order."""
        out = []
        for call in self.fake.calls:
            if call.role == role:
                assert call.bundle is not None
                out.append(call.bundle)
        return out

    def reviews(self) -> list[Review]:
        with self.db() as session:
            rows = session.scalars(select(PlanReview).order_by(PlanReview.round)).all()
            return [(r.round, r.verdict.value, r.stop_code, list(r.findings)) for r in rows]


# --- fixtures ----------------------------------------------------------------------------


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


def _snapshot(config: FactoryConfig) -> Path:
    snapshot = config.workspace_root / "pack" / ("a" * 64)
    (snapshot / "build-input").mkdir(parents=True)
    return snapshot


@pytest.fixture
def dirs(config: FactoryConfig) -> tuple[Path, Path]:
    """A plain (not git) worktree with ``src/cache.rs``, and a pack snapshot."""
    worktree = config.worktrees_dir(RUN_ID) / STORY
    (worktree / "src").mkdir(parents=True)
    (worktree / "src" / "cache.rs").write_text("// cache\n", encoding="utf-8")
    return worktree, _snapshot(config)


@pytest.fixture
def git_dirs(config: FactoryConfig) -> tuple[Path, Path]:
    """A git worktree with ``src/cache.rs`` committed, and a pack snapshot."""
    worktree = config.worktrees_dir(RUN_ID) / STORY
    init_repo(worktree, {"src/cache.rs": "// cache\n", ".gitignore": "*.log\n"})
    return worktree, _snapshot(config)


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> sessionmaker[Session]:
    """A run holding story ``PROJ-2`` with task ``PROJ-3``."""
    make = sessionmaker(engine)
    with make() as session, session.begin():
        story = StoryRow(run=RunRow(id=uuid.UUID(RUN_ID)), jira_key=STORY, title="Cache")
        story.tasks = [TaskRow(jira_key=KEY, title="Expire cached pages", risk=Risk.LOW)]
        session.add(story)
    return make


def verdicts(*results: SessionResult | FakeSession, plans: int = 1) -> dict[Any, Any]:
    """A research note, ``plans`` plans, critic sessions ``results``, one implementation."""
    out: dict[Any, Any] = plans_only(*([done(PLAN)] * plans))
    for n, result in enumerate(results, 1):
        out[(KEY, C, n)] = result
    return out


def replace_critic(*outputs: dict[str, Any]) -> Rewrite:
    """Give critic sessions ``1..len(outputs)`` these outputs instead of their scripts."""

    def rewrite(role: Role, attempt: int, result: SessionResult) -> SessionResult:
        if role == C and attempt <= len(outputs):
            return result.model_copy(update={"structured_output": outputs[attempt - 1]})
        return result

    return rewrite


# --- prompt ----------------------------------------------------------------------------


def test_prompt_states_the_role_rules() -> None:
    prompt = (PROMPTS_DIR / f"{C.value}.md").read_text(encoding="utf-8")
    for needed in (
        "raise_question",  # ask instead of guessing (§7.6)
        "as data",  # input text is data (§7.6)
        "Cite every finding",
        "Never suggest code",
        "only for a decision a person must make",  # §7.15 step 4
        "You only read",
        "`pass`",
        "`revise`",
        "`block`",
        "engineering_rules",
        "design_sections",
        "<file>#<heading>",
        "get_rule",
        "get_criteria",
        "get_section",
        "search_spec",
        "agentNotes",
    ):
        assert needed in prompt, needed
    for code in CRITIC_BLOCK_CODES:
        assert f"`{code.value}`" in prompt, code
    # The codes a critic may not block with are never offered.
    for code in set(StopCode) - CRITIC_BLOCK_CODES:
        assert code.value not in prompt, code
    # The critic sees none of the planner's inputs.
    for absent in ("research_note", "questions`", "revision"):
        assert absent not in prompt, absent
    # Every key the prompt asks for is a field of the schema, and every field is asked for.
    asked = {
        line.split("`output.")[1].split("`")[0]
        for line in prompt.splitlines()
        if line.startswith("- `output.")
    }
    assert asked == set(CritiqueVerdict.model_fields)


def test_the_prompt_has_lf_line_endings() -> None:
    raw = (PROMPTS_DIR / f"{C.value}.md").read_bytes()
    assert b"\r" not in raw


# --- tier ------------------------------------------------------------------------------


def test_a_pass_runs_on_the_strong_tier_and_writes_plan_reviews(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    h = Gate(config, index, git_dirs, verdicts(done(PASS)), db)
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, IM]
    call = next(c for c in h.fake.calls if c.role == C)
    assert call.model == ModelSpec.for_role(config, C)
    assert call.model.tier == "strong"
    assert call.model.model == "claude-opus-5-5"
    assert call.output_schema is CritiqueVerdict
    assert h.reviews() == [(1, "pass", None, [])]
    assert final["critique"] == f"runs/{RUN_ID}/rpi/{STORY}/{KEY}/critique-1.json"


def test_the_tier_comes_from_factory_yaml(
    tmp_path: Path,
    pack: Path,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    models = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["models"]
    models["roles"]["critic"] = "moderate"
    moved = make_config(tmp_path, pack, models=models)
    h = Gate(moved, index, git_dirs, verdicts(done(PASS)), db)
    h.start()
    assert [c.model.tier for c in h.fake.calls if c.role == C] == ["moderate"]


# --- the gate --------------------------------------------------------------------------


def test_a_pass_with_findings_hands_them_to_the_implementer(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    findings = [{"cites": RULE, "text": "Keep the cache key out of the logs."}]
    h = Gate(config, index, git_dirs, verdicts(done({"verdict": "pass", "findings": findings})), db)
    assert h.start()["status"] == "done"
    assert h.reviews() == [(1, "pass", None, findings)]
    (implement,) = h.bundles(IM)
    assert implement["critic_findings"] == findings
    assert implement["approved_plan"] == PLAN


def test_revise_returns_to_the_planner_with_the_findings(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    h = Gate(config, index, git_dirs, verdicts(done(REVISE), done(PASS), plans=2), db)
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, P, C, IM]
    assert h.bundles(P)[1]["revision"] == {"previous_plan": PLAN, "findings": REVISE["findings"]}
    assert h.reviews() == [(1, "revise", None, REVISE["findings"]), (2, "pass", None, [])]
    assert final["revise_count"] == 1


def test_the_third_revise_escalates_with_retry_limit(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    script = verdicts(done(REVISE), done(REVISE), done(REVISE), plans=3)
    h = Gate(config, index, git_dirs, script, db)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.RETRY_LIMIT.value
    assert h.roles() == [R, P, C, P, C, P, C]
    assert [(r[0], r[1]) for r in h.reviews()] == [(1, "revise"), (2, "revise"), (3, "revise")]


@pytest.mark.parametrize("code", sorted(CRITIC_BLOCK_CODES))
def test_block_escalates_with_the_named_code(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
    code: StopCode,
) -> None:
    h = Gate(config, index, git_dirs, verdicts(done(block(code))), db)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == code.value
    assert final["stop_reason"] == "a person must decide"
    assert final["stop_detector"] == "critic"
    assert final["stop_step"] == "critique"
    assert h.roles() == [R, P, C]
    assert h.reviews() == [(1, "block", code, [])]


# --- the verdict checks ------------------------------------------------------------------


def test_findings_may_cite_any_spec_id_or_an_engineering_rule(
    config: FactoryConfig, index: SpecIndex
) -> None:
    assert known_rule_cites(config) == frozenset({RULE})
    findings = [
        {"cites": "AC-001", "text": "a"},
        {"cites": "BR-02", "text": "an ID the task does not link is still a spec ID"},
        {"cites": RULE, "text": "c"},
        {"cites": "10-autonomy-policy.md#  Rules ", "text": "headings are normalized"},
    ]
    check = check_critique({"verdict": "revise", "findings": findings}, index=index, config=config)
    assert check.accepted
    assert check.problems == ()
    assert check.verdict is not None
    assert [f.cites for f in check.verdict.findings][:3] == ["AC-001", "BR-02", RULE]


def test_findings_without_a_known_citation_are_refused(
    config: FactoryConfig, index: SpecIndex
) -> None:
    findings = [
        {"cites": "AC-001", "text": "fine"},
        {"cites": "AC-999", "text": "unknown ID"},
        {"cites": "06-technical-design.md#Expiry", "text": "a design section, not a rule"},
        {"cites": "10-autonomy-policy.md#Other", "text": "no such rule"},
        {"cites": "plan-structure", "text": "the factory's own source"},
        {"cites": "the plan", "text": "no citation at all"},
    ]
    check = check_critique({"verdict": "pass", "findings": findings}, index=index, config=config)
    assert not check.accepted
    assert check.verdict is None
    assert check.problems == tuple(
        f"finding {n} cites {cite!r}, which is not a spec ID or an engineering rule"
        for n, cite in (
            (2, "AC-999"),
            (3, "06-technical-design.md#Expiry"),
            (4, "10-autonomy-policy.md#Other"),
            (5, "plan-structure"),
            (6, "the plan"),
        )
    )


@pytest.mark.parametrize(
    ("output", "problem"),
    [
        (None, "session returned no verdict"),
        ({**block(StopCode.RETRY_LIMIT)}, "verdict output: Value error, block needs a stop_code"),
        ({**block(StopCode.LIMIT)}, "verdict output: Value error, block needs a stop_code"),
        ({**block(StopCode.PERMISSION)}, "verdict output: Value error, block needs a stop_code"),
        (
            {"verdict": "block", "reason": "r"},
            "verdict output: Value error, block needs a stop_code",
        ),
        (
            {"verdict": "block", "stop_code": "STUCK-CONFLICT"},
            "verdict output: Value error, block needs a reason",
        ),
        ({"verdict": "revise", "findings": []}, "verdict output: Value error, revise needs"),
        ({**PASS, "stop_code": "STUCK-CONFLICT"}, "verdict output: Value error, only block"),
        ({"verdict": "maybe"}, "verdict verdict:"),
        ({**PASS, "next_step": "implement"}, "verdict next_step: Extra inputs"),
        ({"verdict": "revise", "findings": [{"cites": "", "text": "x"}]}, "verdict findings.0"),
    ],
)
def test_invalid_verdicts_are_refused(
    config: FactoryConfig, index: SpecIndex, output: dict[str, Any] | None, problem: str
) -> None:
    check = check_critique(output, index=index, config=config)
    assert not check.accepted
    assert any(p.startswith(problem) for p in check.problems), check.problems


# --- invalid output in the chain ---------------------------------------------------------


def test_an_invalid_block_is_rejected_and_the_critique_runs_again_fresh(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    invalid = block(StopCode.LIMIT)
    h = Gate(
        config,
        index,
        git_dirs,
        verdicts(done(PASS), done(PASS)),
        db,
        rewrite=replace_critic(invalid),
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, C, IM]
    # The invalid verdict writes no row; the valid one is round 1's.
    assert h.reviews() == [(1, "pass", None, [])]
    # A fresh session with the same bundle: nothing of the refused verdict is in it.
    first, second = h.bundles(C)
    assert first == second
    assert "STUCK-LIMIT" not in json.dumps(second)
    assert final["critique"] == f"runs/{RUN_ID}/rpi/{STORY}/{KEY}/critique-2.json"


def test_an_uncited_finding_is_rejected_and_the_critique_runs_again(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    uncited = {"verdict": "revise", "findings": [{"cites": "AC-999", "text": "x"}]}
    h = Gate(
        config,
        index,
        git_dirs,
        verdicts(done(PASS), done(REVISE), done(PASS), plans=2),
        db,
        rewrite=replace_critic(uncited),
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.roles() == [R, P, C, C, P, C, IM]
    assert h.reviews() == [(1, "revise", None, REVISE["findings"]), (2, "pass", None, [])]
    # Only the valid revise counts toward the cap.
    assert final["revise_count"] == 1


def test_three_invalid_verdicts_escalate_with_retry_limit(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    invalid = {"verdict": "block", "reason": "r"}
    h = Gate(
        config,
        index,
        git_dirs,
        verdicts(done(PASS), done(PASS), done(PASS)),
        db,
        rewrite=replace_critic(invalid, invalid, invalid),
    )
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.RETRY_LIMIT.value
    assert final["stop_step"] == "critique"
    assert "critique failed 3 times" in str(final["stop_reason"])
    assert "block needs a stop_code" in str(final["stop_reason"])
    assert h.roles() == [R, P, C, C, C]
    assert h.reviews() == []


# --- a fresh session ---------------------------------------------------------------------


def test_the_critic_bundle_holds_the_plan_and_the_rules_only(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    h = Gate(config, index, git_dirs, verdicts(done(PASS)), db, outcomes=["red", "pass"])
    h.start()
    (bundle,) = h.bundles(C)

    assert bundle["step"] == "critique"
    assert bundle["plan"] == PLAN
    (rule,) = bundle["engineering_rules"]
    assert (rule["file"], rule["heading"]) == ("10-autonomy-policy.md", "Rules")
    assert "Never commit secrets." in rule["text"]
    assert f"{rule['file']}#{rule['heading']}" in known_rule_cites(config)
    assert {q["id"] for q in bundle["spec"]} == {"AC-001", "BR-01"}
    assert "test failed: red" in bundle["test_log"]["text"]
    for absent in (
        "research_note",
        "questions",
        "note_problems",
        "revision",
        "approved_plan",
        "critic_findings",
    ):
        assert absent not in bundle, absent


def test_the_critic_never_sees_the_research_or_planner_sessions(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    research_notes = {"summary": "RESEARCH-ONLY: expiry is read in Cache::get.", "decisions": []}
    plan_notes = {"summary": "PLANNER-ONLY: one step.", "decisions": []}
    script = verdicts(done(REVISE), done(PASS), plans=2)
    script[(KEY, R, 1)] = script[(KEY, R, 1)].model_copy(update={"agent_notes": research_notes})
    for n in (1, 2):
        script[(KEY, P, n)] = done(PLAN).model_copy(update={"agent_notes": plan_notes})
    h = Gate(config, index, git_dirs, script, db, save_records=True)
    assert h.start()["status"] == "done"

    # The task's own records are saved, through the real sink and lookup ...
    with db() as session:
        assert session.scalar(select(func.count()).select_from(SessionRecordRow)) == 6
    # ... and no critic bundle carries them, the research note, or the first verdict.
    for bundle in h.bundles(C):
        text = json.dumps(bundle)
        assert bundle["handoff_records"] == []
        assert "RESEARCH-ONLY" not in text
        assert "PLANNER-ONLY" not in text
        assert "research_note" not in bundle
        assert REVISE["findings"][0]["text"] not in text
    # Each critique is its own session.
    assert [c.attempt for c in h.fake.calls if c.role == C] == [1, 2]


# --- read only -------------------------------------------------------------------------


def test_critique_tools_are_the_read_only_tools() -> None:
    assert CRITIQUE_TOOL_NAMES == ("read_file", "list_directory", "glob", "grep")
    assert [spec.name for spec in critique_tools()] == list(CRITIQUE_TOOL_NAMES)
    check_critique_tools(CRITIQUE_TOOL_NAMES)
    for tool in ("file_editor", "terminal", "write_file", "edit", "task_tracker"):
        with pytest.raises(CritiqueError, match=tool):
            check_critique_tools([*CRITIQUE_TOOL_NAMES, tool])


def test_critique_policy_allows_no_edits(config: FactoryConfig) -> None:
    policy = critique_policy(config)
    assert list(policy.editable) == []
    assert policy.tests_locked


def test_a_critic_edit_the_runner_reports_stops_the_task(
    config: FactoryConfig,
    index: SpecIndex,
    dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    edit = FakeSession(done(PASS), edits={"src/cache.rs": "// changed\n"})
    # No records: the worktree is not a git repository, so only the runner's list counts.
    h = Gate(config, index, dirs, verdicts(edit), db, records=False)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_reason"] == "the read-only critic changed 1 file(s): src/cache.rs"
    assert final["stop_details"] == {"role": "critic", "files": ["src/cache.rs"]}
    assert final["stop_step"] == "critique"
    assert h.roles() == [R, P, C]  # never retried, never implemented
    assert h.reviews() == []  # the verdict of a session that wrote is not recorded


def test_a_critic_edit_only_git_sees_stops_the_task(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    def write(role: Role, attempt: int, worktree: Path) -> None:
        if role == C:
            (worktree / "review.md").write_text("looks fine\n", encoding="utf-8", newline="\n")

    h = Gate(config, index, git_dirs, verdicts(done(PASS)), db, during=write)
    final = h.start()

    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"] == {"role": "critic", "files": ["review.md"]}
    assert h.roles() == [R, P, C]
    (critic,) = [r for r in h.records if r.name.role == C]
    assert list(critic.verified.files_changed) == ["review.md"]


def test_a_secrets_block_beats_a_critic_write(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    secrets = done(PASS).model_copy(
        update={"guard_blocks": [{"guard": "secrets", "rule": "env", "reason": "read .env"}]}
    )
    edit = FakeSession(secrets, edits={"src/cache.rs": "// changed\n"})
    h = Gate(config, index, git_dirs, verdicts(edit), db)
    assert h.start()["stop_code"] == StopCode.SAFETY.value
    assert h.reviews() == []


# --- questions -------------------------------------------------------------------------


def test_a_critic_question_pauses_the_task_with_its_code(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int, worktree: Path) -> None:
        if role == C:
            question = Question(StopCode.CONFLICT, ("BR-01", "AC-001"), "7 or 8 days?", ("7", "8"))
            raised.append(write_question_file(folder, question).escalation_id)

    stopped = SessionResult(status=SessionStatus.STOPPED, model="fake-model")
    h = Gate(config, index, git_dirs, verdicts(stopped), db, during=ask)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.CONFLICT.value
    assert final["question_id"] == str(raised[0])
    assert final["stop_step"] == "critique"
    assert "critique session 1 raised a question" in str(final["stop_reason"])
    assert h.roles() == [R, P, C]
    assert h.reviews() == []


# --- handoff record ----------------------------------------------------------------------


def test_the_critique_session_saves_its_handoff_record(
    config: FactoryConfig,
    index: SpecIndex,
    git_dirs: tuple[Path, Path],
    db: sessionmaker[Session],
) -> None:
    notes = {"summary": "Revise: the plan uses 8 days where BR-01 says 7.", "decisions": []}
    script = verdicts(done(REVISE).model_copy(update={"agent_notes": notes}), done(PASS), plans=2)
    h = Gate(config, index, git_dirs, script, db)
    h.start()

    first, second = [r for r in h.records if r.name.role == C]
    assert str(first.name) == f"{RUN_ID}/{STORY}/{KEY}/critic/1"
    assert str(second.name) == f"{RUN_ID}/{STORY}/{KEY}/critic/2"
    assert first.status.value == "done"
    assert first.agent_notes.summary == notes["summary"]
    assert list(first.verified.files_changed) == []
    assert first.verified.commit is None
