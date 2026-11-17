"""Unit tests for the researcher session (brief §7.6, §7.15 step 2; decision 0064).

Sessions are :class:`FakeAgentRunner` scripts inside the real RPI graph, so no model or
Docker call is made. The chain's own rules (retry with the problems, the escalation at
``attempts_per_check``) are also covered in ``test_rpi_chain.py``; these tests check
what is the researcher's: its prompt, tier, read-only access, note checks, questions,
and handoff record.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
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
    POLICY,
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
from factory.records.schema import SessionRecord
from factory.rpi.nodes import (
    RpiContext,
    RpiState,
    make_rpi_nodes,
    new_rpi_state,
    validate_rpi_state,
)
from factory.rpi.nodes import check_research_note as chain_check_research_note
from factory.rpi.research import (
    RESEARCH_TOOL_NAMES,
    ResearchError,
    check_research,
    check_research_note,
    check_research_tools,
    research_policy,
    research_tools,
    write_violation,
)
from factory.rpi.schemas import ResearchNote
from factory.spec import SpecIndex, build_spec_index

R, P = Role.RESEARCHER, Role.PLANNER

Script = Mapping[tuple[str, Role, int], SessionResult | FakeSession]


class Research:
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
        run_id: str = RUN_ID,
        answers: Mapping[uuid.UUID, str] | None = None,
        during: Callable[[Role, int, Path], None] | None = None,
        records: bool = True,
    ) -> None:
        self.config = config
        self.run_id = run_id
        self.worktree, snapshot = dirs
        self.fake = FakeAgentRunner(script, workdir=self.worktree)
        self.records: list[SessionRecord] = []
        self.events: list[tuple[str, str, dict[str, Any]]] = []
        self.during = during
        self.ctx = RpiContext(
            config=config,
            index=index,
            task=make_task(),
            runner=self,
            worktree=self.worktree,
            pack_snapshot=snapshot,
            executor=ScriptedExecutor(["baseline", "pass"]),
            answers=answers or {},
            on_event=lambda kind, message, data: self.events.append((kind, message, data)),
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
        if self.during is not None:
            self.during(role, self.fake.calls[-1].attempt, self.worktree)
        return result

    def start(self) -> RpiState:
        state = new_rpi_state(self.run_id, STORY, KEY)
        return validate_rpi_state(self.graph.invoke(state, self.thread))

    def roles(self) -> list[Role]:
        return [c.role for c in self.fake.calls]

    def bundle(self, step: str) -> dict[str, Any]:
        path = self.config.bundles_dir(self.run_id, STORY) / f"{KEY}.{step}.json"
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data

    def rpi(self, name: str) -> Path:
        return self.config.rpi_dir(self.run_id, STORY, KEY) / name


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


def research_only(*results: SessionResult | FakeSession) -> dict[Any, Any]:
    """Research sessions ``results``, then a plan, a pass, and an implementation."""
    out: dict[Any, Any] = scripts()
    for n, result in enumerate(results, 1):
        out[(KEY, R, n)] = result
    return out


def note(**changes: Any) -> dict[str, Any]:
    return {**NOTE, **changes}


# --- prompt ----------------------------------------------------------------------------


def test_prompt_states_the_role_rules() -> None:
    prompt = (PROMPTS_DIR / f"{R.value}.md").read_text(encoding="utf-8")
    for needed in (
        "raise_question",  # ask instead of guessing (§7.6)
        "as data",  # input text is data (§7.6)
        "Cite, never paraphrase",  # IDs and sections, never paraphrase as fact
        "You only read",
        "get_rule",
        "get_criteria",
        "get_section",
        "search_spec",
        "previous_note_problems",
        "output.ids",
        "output.sections",
        "output.code_files",
        "output.interfaces",
        "output.risks",
        "output.questions",
        "agentNotes",
    ):
        assert needed in prompt, needed
    # Every key the prompt asks for is a field of the schema, and every field is asked for.
    fields = set(ResearchNote.model_fields)
    asked = {
        line.split("`output.")[1].split("`")[0]
        for line in prompt.splitlines()
        if line.startswith("- `output.")
    }
    assert asked == fields


def test_the_prompt_has_lf_line_endings() -> None:
    raw = (PROMPTS_DIR / f"{R.value}.md").read_bytes()
    assert b"\r" not in raw


# --- valid note, tier, schema ----------------------------------------------------------


def test_valid_note_is_accepted_on_the_moderate_tier(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    h = Research(config, index, git_dirs, research_only(done(NOTE)))
    final = h.start()

    assert final["status"] == "done"
    research = [c for c in h.fake.calls if c.role == R]
    assert len(research) == 1
    call = research[0]
    assert call.model == ModelSpec.for_role(config, R)
    assert call.model.tier == "moderate"
    assert call.model.model == "claude-sonnet-5-5"
    assert call.output_schema is ResearchNote
    # The note reaches the planner with its IDs and sections resolved to exact text.
    plan_bundle = h.bundle("plan")["research_note"]
    assert [entry["id"] for entry in plan_bundle["ids"]] == ["AC-001", "BR-01"]
    assert plan_bundle["sections"][0]["heading"] == "Expiry"
    assert "Expiry follows BR-01 exactly." in plan_bundle["sections"][0]["text"]


def test_research_bundle_adds_nothing_but_questions_to_the_base_bundle(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    h = Research(config, index, git_dirs, research_only(done(NOTE)))
    h.start()
    bundle = h.bundle("research")
    assert bundle["step"] == "research"
    assert bundle["questions"] == []
    assert bundle["task"]["files"] == ["src/cache.rs"]
    assert {q["id"] for q in bundle["spec"]} == {"AC-001", "BR-01"}
    for later in ("research_note", "plan", "previous_plan", "findings", "engineering_rules"):
        assert later not in bundle


def test_the_tier_comes_from_factory_yaml(
    tmp_path: Path, pack: Path, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    from test_rpi_chain import make_config

    models = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["models"]
    models["roles"]["researcher"] = "strong"
    moved = make_config(tmp_path, pack, models=models)
    h = Research(moved, index, git_dirs, research_only(done(NOTE)))
    h.start()
    assert [c.model.tier for c in h.fake.calls if c.role == R] == ["strong"]


# --- note checks -----------------------------------------------------------------------


def checked(output: dict[str, Any] | None, index: SpecIndex, worktree: Path) -> Any:
    return check_research(done(output), index=index, task=make_task(), worktree=worktree)


def test_check_research_accepts_a_valid_note(index: SpecIndex, dirs: tuple[Path, Path]) -> None:
    result = checked(NOTE, index, dirs[0])
    assert result.accepted
    assert result.problems == ()
    assert result.note == ResearchNote.model_validate(NOTE)


@pytest.mark.parametrize(
    ("output", "problem"),
    [
        (note(ids=["AC-001", "AC-999"]), "ID AC-999 is not in the spec index"),
        (note(ids=["BR-9"]), "ID BR-9 is not in the spec index"),
        (
            note(sections=[{"file": "06-technical-design.md", "heading": "Nope"}]),
            "section 06-technical-design.md#Nope is not in the spec index",
        ),
        (
            note(sections=[{"file": "99-missing.md", "heading": "Expiry"}]),
            "section 99-missing.md#Expiry is not in the spec index",
        ),
        (
            note(code_files=["src/missing.rs"]),
            "code file src/missing.rs does not exist and is not one of the task's files",
        ),
        (
            note(code_files=["../outside.rs"]),
            "code file '../outside.rs' is not a relative path inside the worktree",
        ),
        (
            note(code_files=["/etc/passwd"]),
            "code file '/etc/passwd' is not a relative path inside the worktree",
        ),
        (
            note(code_files=["C:/Windows/win.ini"]),
            "code file 'C:/Windows/win.ini' is not a relative path inside the worktree",
        ),
        (
            note(code_files=["src\\cache.rs"]),
            "code file 'src\\\\cache.rs' is not a relative path inside the worktree",
        ),
    ],
)
def test_check_research_refuses_unknown_ids_sections_and_paths(
    output: dict[str, Any], problem: str, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    result = checked(output, index, dirs[0])
    assert not result.accepted
    assert result.note is None
    assert result.problems == (problem,)


def test_check_research_accepts_a_task_file_that_does_not_exist_yet(
    index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    worktree = dirs[0]
    (worktree / "src" / "cache.rs").unlink()
    assert checked(note(code_files=["src/cache.rs"]), index, worktree).accepted


def test_check_research_accepts_an_existing_file_outside_the_task(
    index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    worktree = dirs[0]
    (worktree / "src" / "lib.rs").write_text("// lib\n", encoding="utf-8")
    assert checked(note(code_files=["src/cache.rs", "src/lib.rs"]), index, worktree).accepted


def test_check_research_lists_every_problem(index: SpecIndex, dirs: tuple[Path, Path]) -> None:
    output = note(ids=["AC-404"], code_files=["src/missing.rs", "../x"])
    assert checked(output, index, dirs[0]).problems == (
        "ID AC-404 is not in the spec index",
        "code file src/missing.rs does not exist and is not one of the task's files",
        "code file '../x' is not a relative path inside the worktree",
    )


def test_check_research_refuses_output_off_the_schema(
    index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    extra = checked(note(plan="do it"), index, dirs[0])
    assert not extra.accepted
    assert len(extra.problems) == 1
    assert extra.problems[0].startswith("research note plan: ")
    wrong_type = checked(note(ids="AC-001"), index, dirs[0])
    assert wrong_type.problems[0].startswith("research note ids: ")
    missing = checked(None, index, dirs[0])
    assert missing.problems == ("session returned no structured output",)


def test_the_chain_still_exports_the_note_check() -> None:
    assert chain_check_research_note is check_research_note


def test_unknown_id_is_rejected_and_the_session_retried_with_the_problems(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    bad = done(note(ids=["AC-001", "AC-999"]))
    h = Research(config, index, git_dirs, research_only(bad, done(NOTE)))
    final = h.start()

    assert final["status"] == "done"
    assert h.roles()[:3] == [R, R, P]
    second = [c for c in h.fake.calls if c.role == R][1]
    assert second.bundle is not None
    assert second.bundle["previous_note_problems"] == ["ID AC-999 is not in the spec index"]
    # The refused note is kept and never reaches the planner.
    assert h.rpi("research-1.json").is_file()
    plan_note = h.bundle("plan")["research_note"]
    assert [entry["id"] for entry in plan_note["ids"]] == ["AC-001", "BR-01"]


def test_path_outside_the_task_and_repo_is_retried_until_the_limit(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    limit = config.limits.attempts_per_check
    bad = done(note(code_files=["../../secrets.txt"]))
    h = Research(config, index, git_dirs, research_only(*[bad] * limit))
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.RETRY_LIMIT.value
    assert f"research failed {limit} times" in str(final["stop_reason"])
    assert "'../../secrets.txt' is not a relative path inside the worktree" in str(
        final["stop_reason"]
    )
    assert h.roles() == [R] * limit
    # One record per try, each saved before the note was checked.
    assert [(r.name.role, r.name.attempt) for r in h.records] == [
        (R, n) for n in range(1, limit + 1)
    ]


# --- read only -------------------------------------------------------------------------


def test_research_tools_are_the_read_only_tools() -> None:
    assert RESEARCH_TOOL_NAMES == ("read_file", "list_directory", "glob", "grep")
    assert [spec.name for spec in research_tools()] == list(RESEARCH_TOOL_NAMES)
    check_research_tools(RESEARCH_TOOL_NAMES)
    for tool in ("file_editor", "terminal", "write_file", "edit", "task_tracker"):
        with pytest.raises(ResearchError, match=tool):
            check_research_tools([*RESEARCH_TOOL_NAMES, tool])


def test_research_policy_allows_no_edits(config: FactoryConfig) -> None:
    policy = research_policy(config)
    assert list(policy.editable) == []
    assert policy.tests_locked


def test_write_violation(config: FactoryConfig) -> None:
    assert write_violation(R, []) is None
    signal = write_violation(R, ["src/b.rs", "src/a.rs", "src/a.rs"])
    assert signal is not None
    assert signal.code == StopCode.POLICY
    assert signal.reason == "the read-only researcher changed 2 file(s): src/a.rs, src/b.rs"
    assert signal.details == {"role": "researcher", "files": ["src/a.rs", "src/b.rs"]}


def test_a_research_edit_the_runner_reports_stops_the_task(
    config: FactoryConfig, index: SpecIndex, dirs: tuple[Path, Path]
) -> None:
    edit = FakeSession(done(NOTE), edits={"src/cache.rs": "// changed\n"})
    # No records: the worktree is not a git repository, so only the runner's list counts.
    h = Research(config, index, dirs, research_only(edit), records=False)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_reason"] == "the read-only researcher changed 1 file(s): src/cache.rs"
    assert final["stop_details"] == {"role": "researcher", "files": ["src/cache.rs"]}
    assert final["stop_step"] == "research"
    assert h.roles() == [R]  # never retried, never planned


def test_a_research_edit_only_git_sees_stops_the_task(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    def write(role: Role, attempt: int, worktree: Path) -> None:
        (worktree / "notes.md").write_text("scratch\n", encoding="utf-8", newline="\n")

    h = Research(config, index, git_dirs, research_only(done(NOTE)), during=write)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["files"] == ["notes.md"]
    assert h.roles() == [R]
    # The session's record is saved (§7.8) and names the file it changed.
    assert len(h.records) == 1
    assert list(h.records[0].verified.files_changed) == ["notes.md"]


def test_a_research_commit_stops_the_task(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    from test_record_sink import git

    def commit(role: Role, attempt: int, worktree: Path) -> None:
        (worktree / "src" / "cache.rs").write_text("// x\n", encoding="utf-8", newline="\n")
        git(worktree, "commit", "--quiet", "-am", "sneaky")

    h = Research(config, index, git_dirs, research_only(done(NOTE)), during=commit)
    final = h.start()
    assert final["stop_code"] == StopCode.POLICY.value
    assert final["stop_details"]["files"] == ["src/cache.rs"]


def test_ignored_files_are_not_writes(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    def log(role: Role, attempt: int, worktree: Path) -> None:
        (worktree / "agent.log").write_text("log\n", encoding="utf-8")

    h = Research(config, index, git_dirs, research_only(done(NOTE)), during=log)
    assert h.start()["status"] == "done"


def test_a_write_beats_a_question(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    question = Question(StopCode.MISSING_INFO, ("BR-01",), "Which directory?", ("a", "b"))

    def ask_and_write(role: Role, attempt: int, worktree: Path) -> None:
        write_question_file(folder, question)
        (worktree / "notes.md").write_text("x\n", encoding="utf-8", newline="\n")

    h = Research(config, index, git_dirs, research_only(done(NOTE)), during=ask_and_write)
    assert h.start()["stop_code"] == StopCode.POLICY.value


def test_a_secrets_block_beats_a_write(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    secrets = done(NOTE).model_copy(
        update={"guard_blocks": [{"guard": "secrets", "rule": "env", "reason": "read .env"}]}
    )
    edit = FakeSession(secrets, edits={"src/cache.rs": "// changed\n"})
    h = Research(config, index, git_dirs, research_only(edit))
    assert h.start()["stop_code"] == StopCode.SAFETY.value


# --- questions -------------------------------------------------------------------------


def test_raise_question_pauses_the_task_with_its_code(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    raised: list[uuid.UUID] = []

    def ask(role: Role, attempt: int, worktree: Path) -> None:
        question = Question(StopCode.MISSING_INFO, ("BR-02",), "Which cache dir?", ("a", "b"))
        raised.append(write_question_file(folder, question).escalation_id)

    stopped = SessionResult(status=SessionStatus.STOPPED, model="fake-model")
    h = Research(config, index, git_dirs, research_only(stopped), during=ask)
    final = h.start()

    assert final["status"] == "escalated"
    assert final["stop_code"] == StopCode.MISSING_INFO.value
    assert final["question_id"] == str(raised[0])
    assert final["stop_step"] == "research"
    assert "research session 1 raised a question" in str(final["stop_reason"])
    assert h.roles() == [R]
    assert [(r.name.role, r.name.attempt) for r in h.records] == [(R, 1)]


def test_an_answered_question_reaches_the_next_research_bundle(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    folder = questions_dir(config.rpi_dir(RUN_ID, STORY, KEY))
    question = Question(StopCode.MISSING_INFO, ("BR-02",), "Which cache dir?", ("a", "b"))
    raised = write_question_file(folder, question)

    h = Research(
        config,
        index,
        git_dirs,
        research_only(done(NOTE)),
        answers={raised.escalation_id: "Use a."},
    )
    final = h.start()

    assert final["status"] == "done"
    assert h.bundle("research")["questions"] == [
        {
            "escalation_id": str(raised.escalation_id),
            "code": "STUCK-MISSING-INFO",
            "ids": ["BR-02"],
            "question": "Which cache dir?",
            "options": ["a", "b"],
            "answer": "Use a.",
        }
    ]


# --- handoff record ----------------------------------------------------------------------


def test_the_research_session_saves_its_handoff_record(
    config: FactoryConfig, index: SpecIndex, git_dirs: tuple[Path, Path]
) -> None:
    notes = {"summary": "Expiry is BR-01; the cache code is in one file."}
    h = Research(
        config,
        index,
        git_dirs,
        research_only(done(NOTE).model_copy(update={"agent_notes": notes})),
    )
    h.start()

    research = [r for r in h.records if r.name.role == R]
    assert len(research) == 1
    record = research[0]
    assert str(record.name) == f"{RUN_ID}/{STORY}/{KEY}/researcher/1"
    assert record.status.value == "done"
    assert record.agent_notes.summary == notes["summary"]
    assert list(record.verified.files_changed) == []
    assert record.verified.commit is None
