"""The isolated holdout test writer (E4-S2-T1, decision 0087).

Covers the verifier guard (reads only ``/holdout``, ``/api-contract``, the tests folder,
and the bundle; writes only the tests folder; no tool but the three and ``finish``), its
hook script, the verifier executor's mounts (never a worktree), the staged API contract,
the holdout snapshot, and :func:`run_holdout_writer` with scripted sessions: the map,
leak checks and retries, guard blocks, reruns, the run-level cost row, and no
``session_records`` row.
"""

from __future__ import annotations

import io
import json
import shutil
import stat
import subprocess
import sys
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from test_rpi_chain import make_config

from factory.agents.container_executor import DockerResult, to_wire
from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.agents.openhands_runner import ExecutionRequest, LlmSettings
from factory.agents.runner import SessionResult
from factory.agents.verifier_guard import (
    VerifierPolicy,
    check_verifier,
    holdout_policy,
    verifier_hook_config,
    write_policy,
)
from factory.checks.limits import CostError, database_cost_sink, run_session_name
from factory.config import FactoryConfig
from factory.db import metadata
from factory.db.models import Cost, Role, SessionStatus, StopCode
from factory.db.models import Run as RunRow
from factory.db.models import SessionRecord as SessionRecordRow
from factory.graph.worktree import WorkspaceError, pack_sha, snapshot_holdout, snapshot_pack
from factory.release.verifier import (
    AC_INDEX_FILE,
    FAILED_EVENT,
    HOLDOUT_TASK,
    MAP_FORMAT,
    WRITTEN_EVENT,
    HoldoutError,
    HoldoutTestReport,
    VerifierContainerExecutor,
    api_contract_dir,
    check_holdout_tests,
    check_mounts,
    holdout_tests_dir,
    holdout_tools,
    leaked_scenarios,
    map_path,
    read_scenarios,
    read_writer_retries,
    retry_holdout_writer,
    run_holdout_writer,
    serve,
    stage_api_contract,
    writer_dir,
)
from factory.spec.index import build_spec_index

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "tests" / "fixtures" / "smoke-pack"
RUN = "7d0f5b3e-2a4c-4b8e-9f61-0c2d3e4f5a6b"
W = Role.HOLDOUT_TEST_WRITER
HOOK = ROOT / "hooks" / "guard_verifier.py"

GOOD_TESTS = {
    "test_conversion.py": (
        "import os\n\n\n"
        "def test_hs_01_lowest_value() -> None:\n"
        "    assert os.environ['STAGING_URL']\n"
    ),
    "test_audit.py": (
        "import os\n\n\ndef test_hs_02_log_kept() -> None:\n    assert os.environ['STAGING_URL']\n"
    ),
}
GOOD_REPORT = {
    "scenarios": [
        {
            "hs_id": "HS-01",
            "ac_ids": ["AC-003"],
            "tests": [{"file": "test_conversion.py", "name": "test_hs_01_lowest_value"}],
        },
        {
            "hs_id": "HS-02",
            "ac_ids": ["AC-003", "AC-004"],
            "tests": [{"file": "test_audit.py", "name": "test_hs_02_log_kept"}],
        },
    ]
}
#: Six words in a row from HS-02's row: "A rejected input leaves the audit log unchanged."
LEAKY = "def test_hs_02_log_kept() -> None:\n    # a rejected input leaves the audit log\n"


# --- fixtures ------------------------------------------------------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    target = tmp_path / "pack"
    shutil.copytree(SMOKE / "build-input", target / "build-input")
    shutil.copytree(SMOKE / "holdout", target / "holdout")
    return target


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return make_config(
        tmp_path,
        pack,
        verifier={"api_contract": ["04-technical-design.md#Conversion", "05-test-plan.md"]},
    )


@pytest.fixture
def sha(config: FactoryConfig, pack: Path) -> str:
    snapshot_pack(pack, config)
    snapshot_holdout(pack, config)
    return pack_sha(pack)


def done(output: dict[str, Any] | None = None, **extra: Any) -> SessionResult:
    return SessionResult(
        status=SessionStatus.DONE,
        model="claude-sonnet-5-5",
        structured_output=output if output is not None else GOOD_REPORT,
        cost_usd=0.25,
        **extra,
    )


def runner(config: FactoryConfig, *sessions: SessionResult | FakeSession) -> FakeAgentRunner:
    scripts = {(HOLDOUT_TASK, W, n): s for n, s in enumerate(sessions, start=1)}
    return FakeAgentRunner(scripts, workdir=holdout_tests_dir(config, RUN))


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, kind: str, _message: str, data: dict[str, Any]) -> None:
        self.seen.append((kind, data))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.seen]


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine("sqlite://")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


# --- the verifier guard -------------------------------------------------------------------

POLICY = holdout_policy(bundle_file="/bundle/HOLDOUT.holdout-1.json")


def _view(path: str) -> dict[str, Any]:
    return {"command": "view", "path": path}


def _create(path: str) -> dict[str, Any]:
    return {"command": "create", "path": path, "file_text": "x = 1\n"}


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("file_editor", _view("/holdout/hidden-scenarios.md")),
        ("file_editor", _view("/holdout")),
        ("file_editor", _view("/api-contract/acceptance-criteria.json")),
        ("file_editor", _view("/verifier/tests/test_a.py")),
        ("file_editor", _view("test_a.py")),
        ("file_editor", _view("/bundle/HOLDOUT.holdout-1.json")),
        ("file_editor", _create("/verifier/tests/test_a.py")),
        ("file_editor", _create("helpers/data.py")),
        ("file_editor", {"command": "str_replace", "path": "/verifier/tests/test_a.py"}),
        ("glob", {"pattern": "**/*.md", "path": "/holdout"}),
        ("glob", {"pattern": "*.py"}),
        ("glob", {"pattern": "/api-contract/*.json"}),
        ("grep", {"pattern": "HS-0[0-9]", "path": "/holdout", "include": "*.md"}),
        ("grep", {"pattern": "def test_"}),
        ("finish", {"message": "done"}),
    ],
)
def test_the_guard_allows_the_writers_own_folders(tool: str, tool_input: dict[str, Any]) -> None:
    assert check_verifier(POLICY, tool, tool_input) is None


@pytest.mark.parametrize(
    ("tool", "tool_input", "rule"),
    [
        ("file_editor", _view("/workspace/src/app.py"), "read-outside"),
        ("file_editor", _view("/pack/build-input/02-business-rules.md"), "read-outside"),
        ("file_editor", _view("/etc/passwd"), "read-outside"),
        ("file_editor", _view("/bundle/guard-policy.json"), "read-outside"),
        ("file_editor", _view("/holdout/../etc/passwd"), "read-outside"),
        ("file_editor", _view("../../workspace"), "read-outside"),
        ("file_editor", _view("/verifier"), "read-outside"),
        ("file_editor", {"command": "view"}, "no-path"),
        ("file_editor", _create("/holdout/hidden-scenarios.md"), "write-outside"),
        ("file_editor", _create("/api-contract/new.md"), "write-outside"),
        ("file_editor", _create("/tmp/x.py"), "write-outside"),
        ("file_editor", _create("/verifier/tests"), "write-outside"),
        ("file_editor", _create("/bundle/guard-policy.json"), "write-outside"),
        ("glob", {"pattern": "*", "path": "/"}, "read-outside"),
        ("glob", {"pattern": "/etc/*"}, "read-outside"),
        ("glob", {"pattern": "../*", "path": "/holdout"}, "read-outside"),
        ("glob", {"pattern": "**/*", "path": "/workspace"}, "read-outside"),
        ("grep", {"pattern": "x", "path": "/home/verifier"}, "read-outside"),
        ("grep", {"pattern": "x", "path": "/holdout", "include": "../*.env"}, "read-outside"),
        ("terminal", {"command": "cat /holdout/hidden-scenarios.md"}, "tool-not-allowed"),
        ("read_file", {"file_path": "/holdout/hidden-scenarios.md"}, "tool-not-allowed"),
        ("apply_patch", {"patch": ""}, "tool-not-allowed"),
    ],
)
def test_the_guard_blocks_everything_else(tool: str, tool_input: dict[str, Any], rule: str) -> None:
    block = check_verifier(POLICY, tool, tool_input)
    assert block is not None
    assert (block.guard, block.rule) == ("verifier", rule)


def test_without_a_bundle_file_the_bundle_folder_is_not_readable() -> None:
    policy = holdout_policy()
    assert check_verifier(policy, "file_editor", _view("/bundle/HOLDOUT.holdout-1.json"))


def test_the_policy_takes_only_absolute_folders() -> None:
    for bad in ("holdout", "/", "/holdout/../etc", "C:\\holdout"):
        with pytest.raises(ValueError):
            VerifierPolicy(read_roots=(bad,), write_roots=("/verifier/tests",), cwd="/x")


def test_one_hook_on_every_tool_that_blocks_on_failure() -> None:
    config = verifier_hook_config()
    (matcher,) = config.pre_tool_use
    assert matcher.matcher == "*"
    (hook,) = matcher.hooks
    assert hook.name == "guard_verifier"
    assert "/opt/factory/hooks/guard_verifier.py" in hook.command
    assert "/bundle/guard-policy.json" in hook.command
    assert hook.command.endswith("|| exit 2")


def _hook(policy_path: Path | None, tool: str, tool_input: dict[str, Any]) -> tuple[int, str]:
    argv = [sys.executable, "-I", str(HOOK)]
    if policy_path is not None:
        argv += ["--policy", str(policy_path)]
    hook_event = {"event_type": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    done_ = subprocess.run(
        argv, input=json.dumps(hook_event), capture_output=True, text=True, check=False
    )
    return done_.returncode, done_.stdout


def test_the_hook_script_allows_with_0_and_blocks_with_2(tmp_path: Path) -> None:
    policy = write_policy(POLICY, tmp_path / "guard-policy.json")
    assert _hook(policy, "file_editor", _view("/holdout/hidden-scenarios.md")) == (0, "")
    code, out = _hook(policy, "file_editor", _view("/workspace/src/app.py"))
    assert code == 2
    deny = json.loads(out)
    assert deny["decision"] == "deny" and deny["guard"] == "verifier"
    assert deny["reason"].startswith("[guard_verifier] reading /workspace/src/app.py")


def test_the_hook_script_blocks_without_a_policy(tmp_path: Path) -> None:
    assert _hook(None, "finish", {})[0] == 2
    assert _hook(tmp_path / "missing.json", "finish", {})[0] == 2


def test_other_hook_events_are_allowed(tmp_path: Path) -> None:
    from factory.agents.verifier_guard import run_verifier_hook

    policy = write_policy(POLICY, tmp_path / "p.json")
    out = io.StringIO()
    stdin = io.StringIO(json.dumps({"event_type": "PostToolUse", "tool_name": "terminal"}))
    assert run_verifier_hook(["--policy", str(policy)], stdin, out) == 0
    assert out.getvalue() == ""


def test_the_writers_tools_have_no_terminal() -> None:
    assert sorted(t.name for t in holdout_tools()) == ["file_editor", "glob", "grep"]


# --- holdout snapshot, scenarios, API contract --------------------------------------------


def test_the_holdout_snapshot_is_a_read_only_copy_by_pack_sha(
    config: FactoryConfig, pack: Path
) -> None:
    target = snapshot_holdout(pack, config)
    assert target == config.holdout_dir() / pack_sha(pack)
    copied = target / "hidden-scenarios.md"
    assert copied.read_bytes() == (pack / "holdout" / "hidden-scenarios.md").read_bytes()
    assert not copied.stat().st_mode & stat.S_IWRITE
    assert snapshot_holdout(pack, config) == target


def test_a_changed_holdout_under_the_same_build_input_is_refused(
    config: FactoryConfig, pack: Path
) -> None:
    snapshot_holdout(pack, config)
    scenarios = pack / "holdout" / "hidden-scenarios.md"
    scenarios.write_text(scenarios.read_text(encoding="utf-8") + "| HS-03 | New. |\n", "utf-8")
    with pytest.raises(WorkspaceError, match="does not match"):
        snapshot_holdout(pack, config)


def test_scenarios_are_read_by_id() -> None:
    scenarios = read_scenarios(SMOKE / "holdout" / "hidden-scenarios.md")
    assert list(scenarios) == ["HS-01", "HS-02"]
    assert scenarios["HS-02"] == "A rejected input leaves the audit log unchanged."


def test_a_file_with_no_scenarios_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "hidden-scenarios.md"
    empty.write_text("# Hidden scenarios\n", encoding="utf-8")
    with pytest.raises(HoldoutError, match="no hidden scenarios"):
        read_scenarios(empty)


def test_six_words_in_a_row_leak_a_scenario_and_five_do_not() -> None:
    scenarios = {"HS-02": "A rejected input leaves the audit log unchanged."}
    assert leaked_scenarios("# A REJECTED input, leaves the audit!", scenarios) == ["HS-02"]
    assert leaked_scenarios("# rejected input leaves the audit", scenarios) == []
    assert leaked_scenarios("assert log == before  # HS-02", scenarios) == []


def test_the_api_contract_holds_the_configured_text_and_every_ac(
    config: FactoryConfig, sha: str
) -> None:
    snapshot = config.pack_snapshot_dir(sha)
    index = build_spec_index(snapshot)
    contract = stage_api_contract(config, RUN, snapshot, index)
    assert contract == api_contract_dir(config, RUN)
    names = sorted(p.relative_to(contract).as_posix() for p in contract.rglob("*"))
    assert names == ["04-technical-design.md", "05-test-plan.md", AC_INDEX_FILE]
    design = (contract / "04-technical-design.md").read_text(encoding="utf-8")
    assert design == index.get_section("04-technical-design.md", "Conversion").rstrip() + "\n"
    plan = snapshot / "build-input" / "05-test-plan.md"
    assert (contract / "05-test-plan.md").read_text(encoding="utf-8") == plan.read_text("utf-8")
    acs = json.loads((contract / AC_INDEX_FILE).read_text(encoding="utf-8"))
    assert [a["id"] for a in acs["acceptance_criteria"]] == ["AC-001", "AC-002", "AC-003", "AC-004"]
    assert acs["acceptance_criteria"][0]["text"] == index.get_by_id("AC-001").text
    # Nothing from holdout/.
    assert "HS-0" not in "".join(p.read_text("utf-8") for p in contract.rglob("*") if p.is_file())


def test_an_unknown_contract_section_is_refused(tmp_path: Path, pack: Path) -> None:
    config = make_config(tmp_path, pack, verifier={"api_contract": ["04-technical-design.md#Nope"]})
    snapshot = snapshot_pack(pack, config)
    with pytest.raises(HoldoutError, match="Nope"):
        stage_api_contract(config, RUN, snapshot, build_spec_index(snapshot))


def test_contract_entries_are_checked_in_the_config(tmp_path: Path, pack: Path) -> None:
    from factory.config import ConfigError

    for bad in ("../holdout/hidden-scenarios.md", "/etc/passwd", "04-technical-design.md#"):
        with pytest.raises(ConfigError):
            make_config(tmp_path, pack, verifier={"api_contract": [bad]})


# --- the report check ----------------------------------------------------------------------

SCENARIOS = {
    "HS-01": "Converting the lowest value returns its result and is logged.",
    "HS-02": "A rejected input leaves the audit log unchanged.",
}
ACS = ["AC-001", "AC-002", "AC-003", "AC-004"]


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def test_a_good_report_passes(tmp_path: Path) -> None:
    _write(tmp_path, GOOD_TESTS)
    found = check_holdout_tests(GOOD_REPORT, scenarios=SCENARIOS, ac_ids=ACS, tests=tmp_path)
    assert found.problems == []
    assert isinstance(found.report, HoldoutTestReport)


def test_report_problems_name_ids_and_files_never_scenario_text(tmp_path: Path) -> None:
    _write(tmp_path, {"test_conversion.py": "def test_other() -> None:\n    pass\n"})
    _write(tmp_path, {"notes.txt": "Converting the lowest value returns its result and is logged"})
    report = {
        "scenarios": [
            {
                "hs_id": "HS-01",
                "ac_ids": ["AC-009"],
                "tests": [
                    {"file": "test_conversion.py", "name": "test_lowest"},
                    {"file": "../test_x.py", "name": "test_hs_01_x"},
                    {"file": "test_gone.py", "name": "test_hs_01_gone"},
                ],
            },
            {"hs_id": "HS-01", "ac_ids": ["AC-001"], "tests": [{"file": "a.py", "name": "test_a"}]},
            {"hs_id": "HS-09", "ac_ids": ["AC-001"], "tests": [{"file": "a.py", "name": "test_a"}]},
        ]
    }
    problems = check_holdout_tests(report, scenarios=SCENARIOS, ac_ids=ACS, tests=tmp_path).problems
    assert "HS-01 is reported more than once" in problems
    assert "HS-09 is not a hidden scenario" in problems
    assert "HS-02 has no tests" in problems
    assert "HS-01: AC-009 is not an acceptance criterion" in problems
    assert "HS-01: test test_lowest must contain 'hs_01' in its name" in problems
    assert "HS-01: test_conversion.py defines no test test_lowest" in problems
    assert any("'../test_x.py' must be a test_*.py path" in p for p in problems)
    assert "HS-01: test file test_gone.py does not exist" in problems
    assert any(p.startswith("notes.txt repeats 6 or more words") for p in problems)
    for scenario in SCENARIOS.values():
        assert all(scenario not in p for p in problems)


def test_an_invalid_report_is_one_problem(tmp_path: Path) -> None:
    outputs: list[dict[str, Any] | None] = [
        None,
        {"scenarios": []},
        {"scenarios": [{"hs_id": "HS-01"}]},
    ]
    for output in outputs:
        found = check_holdout_tests(output, scenarios=SCENARIOS, ac_ids=ACS, tests=tmp_path)
        assert found.report is None and len(found.problems) == 1


# --- run_holdout_writer --------------------------------------------------------------------


def test_the_writer_writes_tests_and_the_hs_to_ac_map(config: FactoryConfig, sha: str) -> None:
    fake = runner(config, FakeSession(done(), edits=GOOD_TESTS))
    events = Events()
    outcome = run_holdout_writer(RUN, sha, config, runner=fake, on_event=events)

    assert outcome.status == "ok" and outcome.sessions == 1 and outcome.stop is None
    assert (
        outcome.map_path == map_path(config, RUN) == config.verifier_dir(RUN) / "hs_to_ac_map.json"
    )
    mapping = json.loads(outcome.map_path.read_text(encoding="utf-8"))
    assert mapping == {
        "format": MAP_FORMAT,
        "run_id": RUN,
        "pack_sha": sha,
        "scenarios": {
            "HS-01": {
                "acs": ["AC-003"],
                "tests": [{"file": "test_conversion.py", "name": "test_hs_01_lowest_value"}],
            },
            "HS-02": {
                "acs": ["AC-003", "AC-004"],
                "tests": [{"file": "test_audit.py", "name": "test_hs_02_log_kept"}],
            },
        },
    }
    assert sorted(p.name for p in holdout_tests_dir(config, RUN).iterdir()) == sorted(GOOD_TESTS)
    assert events.kinds() == [WRITTEN_EVENT]

    (call,) = fake.calls
    assert (call.role, call.task_id, call.model.tier, call.output_schema) == (
        W,
        HOLDOUT_TASK,
        "moderate",
        HoldoutTestReport,
    )
    bundle = call.bundle
    assert bundle is not None
    assert bundle["scenarios"]["ids"] == ["HS-01", "HS-02"]
    assert bundle["scenarios"]["file"] == "/holdout/hidden-scenarios.md"
    assert bundle["api_contract"]["files"] == [
        "/api-contract/04-technical-design.md",
        "/api-contract/05-test-plan.md",
        "/api-contract/acceptance-criteria.json",
    ]
    assert bundle["tests_dir"] == "/verifier/tests" and "revision" not in bundle
    # The bundle names IDs and paths, never a scenario's words.
    text = json.dumps(bundle)
    holdout = config.holdout_snapshot_dir(sha) / "hidden-scenarios.md"
    for scenario in read_scenarios(holdout).values():
        assert leaked_scenarios(text, {"HS": scenario}) == []
    # Every writer file stays under verifier/<run-id>/, nothing under runs/<run-id>/.
    assert call.context_bundle_path.is_relative_to(writer_dir(config, RUN))
    assert not config.runs_dir(RUN).exists()


def test_a_leaking_test_is_rejected_and_written_again(config: FactoryConfig, sha: str) -> None:
    leaky = {**GOOD_TESTS, "test_audit.py": LEAKY}
    fake = runner(
        config,
        FakeSession(done(), edits=leaky),
        FakeSession(done(), edits=GOOD_TESTS),
    )
    events = Events()
    outcome = run_holdout_writer(RUN, sha, config, runner=fake, on_event=events)

    assert outcome.status == "ok" and outcome.sessions == 2
    assert events.kinds() == [FAILED_EVENT, WRITTEN_EVENT]
    second = fake.calls[1].bundle
    assert second is not None
    (problem,) = second["revision"]["problems"]
    assert problem.startswith(
        "test_audit.py repeats 6 or more words in a row from the text of HS-02"
    )
    assert "audit log unchanged" not in json.dumps(second)
    assert "a rejected input" not in (holdout_tests_dir(config, RUN) / "test_audit.py").read_text(
        "utf-8"
    )
    saved = json.loads((writer_dir(config, RUN) / "session-1.json").read_text(encoding="utf-8"))
    assert saved["problems"] == [problem]


def test_retries_used_up_give_stuck_retry_limit(config: FactoryConfig, sha: str) -> None:
    limit = config.limits.attempts_per_check
    sessions = [FakeSession(done(), edits={"test_audit.py": LEAKY}) for _ in range(limit)]
    outcome = run_holdout_writer(RUN, sha, config, runner=runner(config, *sessions))

    assert outcome.status == "failed" and outcome.sessions == limit
    assert outcome.map_path is None and not map_path(config, RUN).exists()
    assert outcome.stop is not None and outcome.stop.code == StopCode.RETRY_LIMIT
    assert outcome.stop.details["limit"] == "attempts_per_check"


def test_a_session_that_does_not_finish_is_a_failed_try(config: FactoryConfig, sha: str) -> None:
    failed = SessionResult(status=SessionStatus.FAILED, model="m")
    fake = runner(config, failed, FakeSession(done(), edits=GOOD_TESTS))
    outcome = run_holdout_writer(RUN, sha, config, runner=fake)
    assert outcome.status == "ok" and outcome.sessions == 2
    assert fake.calls[1].bundle is not None
    assert fake.calls[1].bundle["revision"]["problems"] == ["the session ended failed, not done"]


# --- a session that ran out of room is continued (decision 0131) -------------------------


def _out_of_room(reason: str = "context_limit") -> SessionResult:
    return SessionResult(
        status=SessionStatus.STOPPED,
        model="m",
        stop_reason=reason,
        context_summary="Wrote HS-01; HS-02 left.",
    )


def test_a_context_stop_is_continued_from_its_files(config: FactoryConfig, sha: str) -> None:
    from factory.release.verifier import CONTINUED_EVENT

    half = {"test_conversion.py": GOOD_TESTS["test_conversion.py"]}
    fake = runner(
        config,
        FakeSession(_out_of_room(), edits=half),
        FakeSession(done(), edits=GOOD_TESTS),
    )
    events = Events()
    outcome = run_holdout_writer(RUN, sha, config, runner=fake, on_event=events)
    assert outcome.status == "ok" and outcome.sessions == 2
    second = fake.calls[1].bundle
    assert second is not None and "revision" not in second
    assert second["previous_session"]["files"] == ["test_conversion.py"]
    assert second["previous_session"]["contextSummary"] == "Wrote HS-01; HS-02 left."
    assert CONTINUED_EVENT in events.kinds()


def test_continuations_use_up_no_tries(config: FactoryConfig, sha: str) -> None:
    limit = config.limits.attempts_per_check
    stops = [FakeSession(_out_of_room("max_turns"), edits={}) for _ in range(limit + 1)]
    fake = runner(config, *stops, FakeSession(done(), edits=GOOD_TESTS))
    outcome = run_holdout_writer(RUN, sha, config, runner=fake)
    assert outcome.status == "ok" and outcome.sessions == limit + 2


def test_a_rerun_continues_a_saved_context_stop(config: FactoryConfig, sha: str) -> None:
    first = runner(config, FakeSession(_out_of_room(), edits={"test_conversion.py": "x = 1"}))
    # A crash after the saved context stop: the next process sees session 1 only.
    try:
        run_holdout_writer(RUN, sha, config, runner=first)
    except Exception:
        pass
    again = FakeAgentRunner(
        {(HOLDOUT_TASK, W, 1): FakeSession(done(), edits=GOOD_TESTS)},
        workdir=holdout_tests_dir(config, RUN),
    )
    outcome = run_holdout_writer(RUN, sha, config, runner=again)
    assert outcome.status == "ok" and outcome.sessions == 2
    bundle = again.calls[0].bundle
    assert bundle is not None and bundle["previous_session"]["attempt"] == 1


def test_a_guard_block_stops_the_writer_with_stuck_safety(config: FactoryConfig, sha: str) -> None:
    block = {
        "guard": "verifier",
        "rule": "read-outside",
        "reason": "[guard_verifier] reading /workspace is blocked",
        "tool_name": "file_editor",
    }
    fake = runner(config, FakeSession(done(guard_blocks=[block]), edits=GOOD_TESTS))
    outcome = run_holdout_writer(RUN, sha, config, runner=fake)
    assert outcome.status == "stopped" and outcome.sessions == 1
    assert outcome.stop is not None and outcome.stop.code == StopCode.SAFETY
    assert not map_path(config, RUN).exists()


def test_a_rerun_returns_the_saved_result_with_no_session(config: FactoryConfig, sha: str) -> None:
    first = run_holdout_writer(
        RUN, sha, config, runner=runner(config, FakeSession(done(), edits=GOOD_TESTS))
    )
    again = runner(config)
    assert run_holdout_writer(RUN, sha, config, runner=again) == first
    assert again.calls == []


def test_an_interrupted_run_counts_its_saved_sessions(config: FactoryConfig, sha: str) -> None:
    limit = config.limits.attempts_per_check
    leaky = [FakeSession(done(), edits={"test_audit.py": LEAKY}) for _ in range(limit - 1)]
    fake = runner(config, *leaky)
    # A crash after the last leaky try: the session files are saved, the result is not.
    with pytest.raises(LookupError):
        run_holdout_writer(RUN, sha, config, runner=fake)
    resumed = runner(config, FakeSession(done(), edits=GOOD_TESTS))
    outcome = run_holdout_writer(RUN, sha, config, runner=resumed)
    assert outcome.status == "ok" and outcome.sessions == limit
    (call,) = resumed.calls
    assert call.bundle is not None and call.bundle["attempt"] == limit
    problems = call.bundle["revision"]["problems"]
    assert any(p.startswith("test_audit.py repeats") for p in problems)


# --- a retry after the owner's answer (decision 0139) -------------------------------------


def _used_up(config: FactoryConfig, sha: str) -> int:
    limit = config.limits.attempts_per_check
    sessions = [FakeSession(done(), edits={"test_audit.py": LEAKY}) for _ in range(limit)]
    outcome = run_holdout_writer(RUN, sha, config, runner=runner(config, *sessions))
    assert outcome.status == "failed"
    return limit


def test_a_retry_after_the_answer_starts_fresh_tries_numbered_on(
    config: FactoryConfig, sha: str, engine: Engine
) -> None:
    limit = _used_up(config, sha)
    path = retry_holdout_writer(config, RUN, answer="Use fewer words.", author="owner")
    work = writer_dir(config, RUN)
    assert path == work / "retry-1.json"
    assert read_writer_retries(config, RUN) == [
        {"retry": 1, "after_session": limit, "answer": "Use fewer words.", "author": "owner"}
    ]
    assert not (work / "result.json").exists()
    assert json.loads((work / "result-1.superseded.json").read_text())["status"] == "failed"

    make = sessionmaker(engine)
    with make() as db, db.begin():
        db.add(RunRow(id=uuid.UUID(RUN)))
    scripts = {
        (HOLDOUT_TASK, W, 1): FakeSession(done(), edits={"test_audit.py": LEAKY}),
        (HOLDOUT_TASK, W, 2): FakeSession(done(), edits=GOOD_TESTS),
    }
    fake = FakeAgentRunner(scripts, workdir=holdout_tests_dir(config, RUN))
    sink = database_cost_sink(make, uuid.UUID(RUN))
    outcome = run_holdout_writer(RUN, sha, config, runner=fake, on_cost=sink)

    assert outcome.status == "ok" and outcome.sessions == limit + 2
    first = fake.calls[0].bundle
    assert first is not None and first["attempt"] == limit + 1
    problems = first["revision"]["problems"]
    assert problems[-1] == "The owner's answer to the escalation: Use fewer words."
    assert any(p.startswith("test_audit.py repeats") for p in problems[:-1])
    assert "previous_session" not in first
    with make() as db:
        names = set(db.scalars(select(Cost.session)))
    assert names == {run_session_name(RUN, W, limit + 1), run_session_name(RUN, W, limit + 2)}


def test_a_retry_counts_only_the_tries_after_it(config: FactoryConfig, sha: str) -> None:
    limit = _used_up(config, sha)
    retry_holdout_writer(config, RUN, answer="again")
    scripts = {
        (HOLDOUT_TASK, W, n): FakeSession(done(), edits={"test_audit.py": LEAKY})
        for n in range(1, limit + 1)
    }
    fake = FakeAgentRunner(scripts, workdir=holdout_tests_dir(config, RUN))
    outcome = run_holdout_writer(RUN, sha, config, runner=fake)
    assert outcome.status == "failed" and len(fake.calls) == limit
    assert outcome.stop is not None and outcome.stop.code == StopCode.RETRY_LIMIT
    retry_holdout_writer(config, RUN, answer="once more")
    assert [r["after_session"] for r in read_writer_retries(config, RUN)] == [limit, 2 * limit]


def test_a_retry_is_repeat_safe_and_refuses_an_ok_result(config: FactoryConfig, sha: str) -> None:
    assert retry_holdout_writer(config, RUN, answer="nothing ran") is None
    _used_up(config, sha)
    work = writer_dir(config, RUN)
    first = retry_holdout_writer(config, RUN, answer="go")
    assert retry_holdout_writer(config, RUN, answer="go") is None  # already set aside
    # Interrupted after the retry file: the next call finishes the same retry.
    shutil.copy(work / "result-1.superseded.json", work / "result.json")
    assert retry_holdout_writer(config, RUN, answer="go") == first
    assert len(read_writer_retries(config, RUN)) == 1
    with pytest.raises(HoldoutError, match="empty"):
        shutil.copy(work / "result-1.superseded.json", work / "result.json")
        retry_holdout_writer(config, RUN, answer="  ")


def test_an_ok_result_is_not_retried(config: FactoryConfig, sha: str) -> None:
    fake = runner(config, FakeSession(done(), edits=GOOD_TESTS))
    assert run_holdout_writer(RUN, sha, config, runner=fake).status == "ok"
    with pytest.raises(HoldoutError, match="nothing to retry"):
        retry_holdout_writer(config, RUN, answer="go")


def test_no_snapshot_means_no_session(config: FactoryConfig, pack: Path) -> None:
    with pytest.raises(HoldoutError, match="no holdout snapshot"):
        run_holdout_writer(RUN, pack_sha(pack), config, runner=runner(config))


def test_the_session_saves_no_record_and_one_run_level_cost_row(
    config: FactoryConfig, sha: str, engine: Engine
) -> None:
    make = sessionmaker(engine)
    with make() as db, db.begin():
        db.add(RunRow(id=uuid.UUID(RUN)))
    fake = runner(config, FakeSession(done(), edits=GOOD_TESTS))
    sink = database_cost_sink(make, uuid.UUID(RUN))
    run_holdout_writer(RUN, sha, config, runner=fake, on_cost=sink)

    with make() as db:
        assert db.scalar(select(func.count()).select_from(SessionRecordRow)) == 0
        (cost,) = db.scalars(select(Cost))
    assert cost.session == f"{RUN}/-/-/holdout_test_writer/1" == run_session_name(RUN, W, 1)
    assert (cost.story_id, cost.task_id, cost.role, cost.tier) == (None, None, W, "moderate")
    assert float(cost.cost_usd) == 0.25


def test_a_run_level_name_needs_a_uuid_run_and_a_positive_attempt() -> None:
    with pytest.raises(ValueError):
        run_session_name("run-1", W, 1)
    with pytest.raises(CostError):
        run_session_name(RUN, W, 0)


# --- the verifier container ------------------------------------------------------------------


class FakeDocker:
    def __init__(self, result: DockerResult) -> None:
        self.result = result
        self.args: list[str] = []
        self.stdin = b""
        self.removed: list[str] = []

    def run(self, args: Sequence[str], stdin: bytes, timeout: float) -> DockerResult:
        self.args, self.stdin = list(args), stdin
        return self.result

    def remove(self, name: str) -> None:
        self.removed.append(name)


def _request(bundle: Path, role: Role = W) -> ExecutionRequest:
    return ExecutionRequest(
        role=role,
        task_id=HOLDOUT_TASK,
        instruction="Write the tests.\nContext bundle: /bundle/b.json",
        llm=LlmSettings(
            model="litellm_proxy/claude-sonnet-5-5",
            base_url="http://llm-proxy:4000",
            api_key=SecretStr("sk-session-unit"),
            effort="medium",
            usage_id="u",
        ),
        max_turns=10,
        max_budget_usd=1.0,
        output_schema=HoldoutTestReport,
        bundle_path=bundle,
    )


@pytest.fixture
def staged(config: FactoryConfig, sha: str) -> Path:
    snapshot = config.pack_snapshot_dir(sha)
    stage_api_contract(config, RUN, snapshot, build_spec_index(snapshot))
    holdout_tests_dir(config, RUN).mkdir(parents=True)
    bundle = writer_dir(config, RUN) / "bundle-1.json"
    bundle.parent.mkdir(parents=True)
    bundle.write_text('{"scenarios": {"ids": ["HS-01"]}}\n', encoding="utf-8")
    return bundle


def _mounts(args: list[str]) -> list[str]:
    return [args[i + 1] for i, a in enumerate(args) if a == "--mount"]


def test_the_verifier_mounts_holdout_contract_tests_and_bundle_only(
    config: FactoryConfig, sha: str, staged: Path
) -> None:
    outcome = '{"status": "done"}'
    docker = FakeDocker(DockerResult(0, f"FACTORY-SESSION-OUTCOME {outcome}\n", "log\n"))
    executor = VerifierContainerExecutor(config, run_id=RUN, pack_sha=sha, docker=docker)
    result = executor.execute(_request(staged))
    assert result.status == SessionStatus.DONE

    args = docker.args
    mounts = _mounts(args)
    targets = {m.split("target=")[1].split(",")[0]: m.endswith(",readonly") for m in mounts}
    assert targets == {
        "/holdout": True,
        "/api-contract": True,
        "/verifier/tests": False,
        "/bundle": True,
    }
    sources = [m.split("source=")[1].split(",target")[0] for m in mounts]
    assert sources[0] == str(config.holdout_snapshot_dir(sha).resolve())
    assert all("worktrees" not in s and "runs" not in Path(s).parts for s in sources)
    assert "/workspace" not in " ".join(args) and "/pack" not in targets
    assert args[args.index("--user") + 1] == "10002:10002"
    assert args[args.index("--network") + 1] == "builder-net"
    assert args[args.index("--workdir") + 1] == "/verifier/tests"
    assert "--read-only" in args and not {"-e", "--env", "--env-file"} & set(args)
    assert args[-5:] == [
        "factory-verifier",
        "/opt/factory/.venv/bin/python",
        "-I",
        "-m",
        "factory.release.verifier",
    ]
    assert docker.removed == [args[args.index("--name") + 1]]
    # The staged policy lets the session read its own bundle, nothing else in /bundle.
    stage = Path(sources[3])
    policy = VerifierPolicy.model_validate_json((stage / "guard-policy.json").read_text("utf-8"))
    assert policy == holdout_policy(bundle_file="/bundle/bundle-1.json")
    assert (stage / "bundle-1.json").read_bytes() == staged.read_bytes()
    # The log stays in verifier/<run-id>/.
    name = args[args.index("--name") + 1]
    assert (config.verifier_dir(RUN) / "logs" / f"{name}.log").read_text("utf-8") == "log\n"


def test_the_verifier_runs_only_the_holdout_writer(
    config: FactoryConfig, sha: str, staged: Path
) -> None:
    executor = VerifierContainerExecutor(
        config, run_id=RUN, pack_sha=sha, docker=FakeDocker(DockerResult(0, "", ""))
    )
    with pytest.raises(ValueError, match="only holdout_test_writer"):
        executor.prepare(_request(staged, Role.IMPLEMENTER))


def test_a_worktree_or_builder_mount_is_refused(config: FactoryConfig, sha: str) -> None:
    from factory.agents.container_executor import BindMount

    worktree = config.worktrees_dir(RUN) / "S-1"
    for mounts in (
        [BindMount(worktree, "/verifier/tests", read_only=False)],
        [BindMount(config.pack_snapshot_dir(sha), "/api-contract", read_only=True)],
        [BindMount(config.verifier_dir(RUN) / "tests", "/workspace", read_only=False)],
    ):
        with pytest.raises(HoldoutError):
            check_mounts(mounts, config, run_id=RUN, pack_sha=sha)


def test_the_container_side_refuses_other_roles_and_a_missing_policy(tmp_path: Path) -> None:
    payload = to_wire(_request(tmp_path / "b.json", Role.IMPLEMENTER))
    with pytest.raises(FileNotFoundError):
        serve(payload, policy_path=tmp_path / "missing.json", workdir=tmp_path)
    policy = write_policy(POLICY, tmp_path / "guard-policy.json")
    with pytest.raises(ValueError, match="only holdout_test_writer"):
        serve(payload, policy_path=policy, workdir=tmp_path)
