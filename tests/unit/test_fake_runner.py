"""Unit tests for the agent runner interface and FakeAgentRunner (brief §7.6, §7.16, §11)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, ValidationError

from factory.agents.fake_runner import (
    FakeAgentRunner,
    FakeSession,
    ScriptError,
    ScriptMissingError,
)
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.config import ConfigError, load_config
from factory.db.models import CostMethod, Role, SessionStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
BUNDLE = Path("bundles/S1/T1.md")
MODEL = ModelSpec(
    tier="moderate",
    model="claude-sonnet-5-5",
    effort="medium",
    max_turns=40,
    price_per_mtok={"input": 3.0, "output": 15.0},  # type: ignore[arg-type]
)


class Verdict(BaseModel):
    verdict: Literal["pass", "revise", "block"]
    findings: list[str] = []


def _done(**kwargs: object) -> SessionResult:
    return SessionResult(status=SessionStatus.DONE, model="claude-sonnet-5-5", **kwargs)  # type: ignore[arg-type]


def _run(
    runner: AgentRunner,
    role: Role,
    task_id: str = "T1",
    schema: type[BaseModel] | None = None,
) -> SessionResult:
    return runner.run_session(role, BUNDLE, task_id, MODEL, schema)


# --- scripted results -------------------------------------------------------------


def test_returns_configured_result() -> None:
    scripted = _done(
        checks={"lint": "pass"},
        cost_usd=0.12,
        input_tokens=1000,
        output_tokens=200,
        agent_notes={"summary": "did it", "followUps": []},
    )
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): scripted})
    assert _run(runner, Role.IMPLEMENTER) == scripted


def test_returns_structured_output_validated_against_schema() -> None:
    runner = FakeAgentRunner(
        {
            ("T1", Role.CRITIC, 1): _done(
                structured_output={"verdict": "revise", "findings": ["BR-01"]}
            )
        }
    )
    result = _run(runner, Role.CRITIC, schema=Verdict)
    assert result.structured_output == {"verdict": "revise", "findings": ["BR-01"]}
    assert Verdict.model_validate(result.structured_output).verdict == "revise"


def test_structured_output_gets_schema_defaults() -> None:
    runner = FakeAgentRunner({("T1", Role.CRITIC, 1): _done(structured_output={"verdict": "pass"})})
    assert _run(runner, Role.CRITIC, schema=Verdict).structured_output == {
        "verdict": "pass",
        "findings": [],
    }


def test_applies_file_edits_and_lists_them(tmp_path: Path) -> None:
    (tmp_path / "old.py").write_text("x = 1\n", encoding="utf-8")
    session = FakeSession(
        _done(files_changed=["README.md"]),
        edits={"src/app/main.py": "print('hi')\n", "old.py": None},
    )
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): session}, workdir=tmp_path)
    result = _run(runner, Role.IMPLEMENTER)
    assert (tmp_path / "src/app/main.py").read_text(encoding="utf-8") == "print('hi')\n"
    assert not (tmp_path / "old.py").exists()
    assert result.files_changed == ["README.md", "old.py", "src/app/main.py"]


def test_roles_and_tasks_scripted_separately() -> None:
    runner = FakeAgentRunner(
        {
            ("T1", Role.RESEARCHER, 1): _done(agent_notes={"summary": "research"}),
            ("T1", Role.PLANNER, 1): _done(agent_notes={"summary": "plan"}),
            ("T2", Role.RESEARCHER, 1): _done(agent_notes={"summary": "research T2"}),
        }
    )
    assert _run(runner, Role.PLANNER).agent_notes == {"summary": "plan"}
    assert _run(runner, Role.RESEARCHER, "T2").agent_notes == {"summary": "research T2"}
    assert _run(runner, Role.RESEARCHER).agent_notes == {"summary": "research"}
    assert runner.unused_scripts() == []


def test_attempts_count_per_task_and_role() -> None:
    runner = FakeAgentRunner(
        {
            ("T1", Role.IMPLEMENTER, 1): SessionResult(status=SessionStatus.FAILED, model="m"),
            ("T1", Role.IMPLEMENTER, 2): _done(),
        }
    )
    assert _run(runner, Role.IMPLEMENTER).status == SessionStatus.FAILED
    assert _run(runner, Role.IMPLEMENTER).status == SessionStatus.DONE
    assert [c.attempt for c in runner.calls] == [1, 2]


def test_returns_failed_result() -> None:
    failed = SessionResult(
        status=SessionStatus.FAILED,
        model="claude-haiku-5-5",
        cost_usd=0.01,
        cost_method=CostMethod.COMPUTED,
        agent_notes={"summary": "lint failed"},
    )
    runner = FakeAgentRunner({("T1", Role.CRITIC, 1): failed})
    result = _run(runner, Role.CRITIC, schema=Verdict)  # failed: no output needed
    assert result == failed
    assert result.structured_output is None


def test_records_calls() -> None:
    runner = FakeAgentRunner({("T1", Role.CRITIC, 1): _done(structured_output={"verdict": "pass"})})
    _run(runner, Role.CRITIC, schema=Verdict)
    (call,) = runner.calls
    assert (call.role, call.context_bundle_path, call.task_id, call.model, call.output_schema) == (
        Role.CRITIC,
        BUNDLE,
        "T1",
        MODEL,
        Verdict,
    )


def test_plain_string_role_matches_script() -> None:
    runner = FakeAgentRunner({("T1", Role.PLANNER, 1): _done()})
    assert runner.run_session("planner", BUNDLE, "T1", MODEL, None).status == SessionStatus.DONE  # type: ignore[arg-type]


def test_unused_scripts_listed() -> None:
    runner = FakeAgentRunner({("T1", Role.PLANNER, 1): _done(), ("T1", Role.PLANNER, 2): _done()})
    _run(runner, Role.PLANNER)
    assert runner.unused_scripts() == [("T1", Role.PLANNER, 2)]


# --- script errors ----------------------------------------------------------------


def test_unscripted_session_raises() -> None:
    runner = FakeAgentRunner({("T1", Role.RESEARCHER, 1): _done()})
    with pytest.raises(ScriptMissingError) as info:
        _run(runner, Role.PLANNER)
    assert info.value.key == ("T1", Role.PLANNER, 1)
    assert isinstance(info.value, LookupError)


def test_attempt_past_script_raises() -> None:
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): _done()})
    _run(runner, Role.IMPLEMENTER)
    with pytest.raises(ScriptMissingError, match="attempt 2"):
        _run(runner, Role.IMPLEMENTER)


def test_output_not_matching_schema_raises() -> None:
    runner = FakeAgentRunner(
        {("T1", Role.CRITIC, 1): _done(structured_output={"verdict": "maybe"})}
    )
    with pytest.raises(ScriptError, match="does not match"):
        _run(runner, Role.CRITIC, schema=Verdict)


def test_done_without_requested_output_raises() -> None:
    runner = FakeAgentRunner({("T1", Role.CRITIC, 1): _done()})
    with pytest.raises(ScriptError, match="needs structured output"):
        _run(runner, Role.CRITIC, schema=Verdict)


def test_output_without_schema_raises() -> None:
    runner = FakeAgentRunner({("T1", Role.PLANNER, 1): _done(structured_output={"a": 1})})
    with pytest.raises(ScriptError, match="no schema"):
        _run(runner, Role.PLANNER)


@pytest.mark.parametrize("bad", ["../escape.py", "a/../../escape.py", "."])
def test_edit_outside_workdir_raises(tmp_path: Path, bad: str) -> None:
    work = tmp_path / "work"
    work.mkdir()
    session = FakeSession(_done(), edits={"ok.py": "", bad: "x"})
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): session}, workdir=work)
    with pytest.raises(ScriptError, match="outside the workdir"):
        _run(runner, Role.IMPLEMENTER)
    assert list(tmp_path.rglob("*.py")) == []  # nothing written, not even the valid edit


def test_absolute_edit_path_raises(tmp_path: Path) -> None:
    session = FakeSession(_done(), edits={str(tmp_path / "abs.py"): "x"})
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): session}, workdir=tmp_path)
    with pytest.raises(ScriptError, match="outside the workdir"):
        _run(runner, Role.IMPLEMENTER)


def test_edits_without_workdir_raise() -> None:
    session = FakeSession(_done(), edits={"a.py": "x"})
    runner = FakeAgentRunner({("T1", Role.IMPLEMENTER, 1): session})
    with pytest.raises(ScriptError, match="no workdir"):
        _run(runner, Role.IMPLEMENTER)


# --- SessionResult and ModelSpec --------------------------------------------------


def test_session_result_rejects_unknown_fields_and_negative_cost() -> None:
    with pytest.raises(ValidationError):
        SessionResult(status=SessionStatus.DONE, model="m", surprise=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        SessionResult(status=SessionStatus.DONE, model="m", cost_usd=-1)


def test_session_result_is_plain_json() -> None:
    result = _done(structured_output={"verdict": "pass"}, checks={"lint": "pass"})
    assert SessionResult.model_validate_json(result.model_dump_json()) == result
    assert result.model_dump(mode="json")["status"] == "done"


def test_model_spec_for_role_from_config() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    for role in Role:
        spec = ModelSpec.for_role(config, role)
        tier = config.models.roles[role]
        assert spec.tier == tier
        assert spec.model_dump(exclude={"tier"}) == config.models.tiers[tier].model_dump()
    replan = ModelSpec.for_role(config, Role.IMPLEMENTER, replan=True)
    assert replan.tier == config.models.implementer_replan_tier
    assert (
        ModelSpec.for_role(config, Role.CRITIC, replan=True).tier == config.models.roles["critic"]
    )


def test_model_spec_unknown_role_raises() -> None:
    config = load_config(TEMPLATE, environ=ENV)
    with pytest.raises(ConfigError):
        ModelSpec.for_role(config, "wizard")  # type: ignore[arg-type]
