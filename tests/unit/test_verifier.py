"""The hidden-scenario runner and story reopening (E4-S2-T2, decision 0088).

The holdout tests run through the factory's own pytest runner
(:mod:`factory.release.holdout_pytest`), here on the host with this interpreter in place of
the verifier container, against a local HTTP server standing in for staging. Covers what
each test's outcome records (the compared values, never a message), the per-scenario
results (only ``{hs_id, expected, actual}`` for a failure, scenario text withheld), the
``docker run`` arguments, a run that cannot run (``STUCK-PERMISSION``), and reopening the
stories linked through the HS-to-AC map with their locked tests left alone.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from test_rpi_chain import make_config

from factory.agents import verifier_image
from factory.config import ConfigError, FactoryConfig
from factory.db import metadata
from factory.db.models import Run as RunRow
from factory.db.models import StopCode, StoryStatus
from factory.db.models import Story as StoryRow
from factory.escalation.stop_codes import from_error
from factory.graph.worktree import pack_sha, snapshot_holdout, snapshot_pack
from factory.jira.importer import RunPlan, write_run_plan
from factory.jira.plan_loader import Epic, JiraPlan, Story, Task
from factory.release import holdout_pytest
from factory.release.verifier import (
    MAP_FORMAT,
    OUTCOMES_FILE,
    PASSED_EVENT,
    REOPENED_EVENT,
    RUNNER_FILE,
    SCENARIO_REPORT_FORMAT,
    SCENARIOS_FAILED_EVENT,
    WITHHELD,
    DockerScenarioExecutor,
    HoldoutError,
    HsMapEntry,
    ScenarioReport,
    ScenarioResult,
    ScenarioRun,
    ScenarioRunOutput,
    ScenarioUnavailableError,
    holdout_tests_dir,
    load_hs_map,
    map_path,
    read_scenarios,
    reopen_stories,
    run_hidden_scenarios,
    scenario_docker_args,
    scenario_network,
    scenario_report_path,
    scenario_results,
    scenarios_dir,
    stories_for_acs,
    verify_hidden_scenarios,
)

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / "tests" / "fixtures" / "smoke-pack"
RUN = "7d0f5b3e-2a4c-4b8e-9f61-0c2d3e4f5a6b"
SCENARIO_TEXT = read_scenarios(SMOKE / "holdout" / "hidden-scenarios.md")

# --- a stand-in for staging -----------------------------------------------------------


class _Staging(BaseHTTPRequestHandler):
    """``GET /convert?c=<celsius>`` → the result as text; ``/log`` → the log line count."""

    def do_GET(self) -> None:
        if self.path.startswith("/convert"):
            body = b"-459.6"  # wrong on purpose: HS-01 must fail with expected/actual
        elif self.path == "/log":
            body = b"0"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        pass


@pytest.fixture
def staging() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _Staging)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


HELPER = (
    "import os\nimport urllib.request\n\n\n"
    "def get(path: str) -> str:\n"
    "    with urllib.request.urlopen(os.environ['STAGING_URL'] + path, timeout=5) as r:\n"
    "        return r.read().decode()\n"
)
TESTS = {
    "helpers.py": HELPER,
    "test_conversion.py": (
        "from helpers import get\n\n\n"
        "def test_hs_01_lowest_value() -> None:\n"
        "    assert get('/convert?c=-273.15') == '-459.7'\n"
    ),
    "test_log.py": (
        "import pytest\nfrom helpers import get\n\n\n"
        "@pytest.mark.parametrize('n', [1, 2])\n"
        "def test_hs_02_log_kept(n: int) -> None:\n"
        "    assert get('/log') == '0'\n"
    ),
}


def hs_map_data(**extra: dict[str, Any]) -> dict[str, Any]:
    scenarios: dict[str, Any] = {
        "HS-01": {
            "acs": ["AC-001"],
            "tests": [{"file": "test_conversion.py", "name": "test_hs_01_lowest_value"}],
        },
        "HS-02": {
            "acs": ["AC-003", "AC-004"],
            "tests": [{"file": "test_log.py", "name": "test_hs_02_log_kept"}],
        },
    }
    scenarios.update(extra)
    return {"format": MAP_FORMAT, "run_id": RUN, "pack_sha": "a" * 64, "scenarios": scenarios}


def write_tests(folder: Path, files: dict[str, str] = TESTS) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")


class LocalExecutor:
    """Runs the copied runner with this interpreter, as the container would."""

    def __init__(self) -> None:
        self.runs: list[ScenarioRun] = []

    def run(self, run: ScenarioRun) -> ScenarioRunOutput:
        self.runs.append(run)
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(run.runner_dir / RUNNER_FILE),
                str(run.tests_dir),
                str(run.results_dir / OUTCOMES_FILE),
            ],
            capture_output=True,
            text=True,
            env={**os.environ, "STAGING_URL": run.staging_url},
            check=False,
            timeout=120,
        )
        return ScenarioRunOutput(done.returncode, done.stdout + done.stderr)


class FixedExecutor:
    def __init__(self, output: ScenarioRunOutput, outcomes: dict[str, Any] | None = None):
        self.output = output
        self.outcomes = outcomes
        self.calls = 0

    def run(self, run: ScenarioRun) -> ScenarioRunOutput:
        self.calls += 1
        if self.outcomes is not None:
            (run.results_dir / OUTCOMES_FILE).write_text(json.dumps(self.outcomes))
        return self.output


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, kind: str, _message: str, data: dict[str, Any]) -> None:
        self.seen.append((kind, data))

    def kinds(self) -> list[str]:
        return [k for k, _ in self.seen]


# --- the runner inside the container ----------------------------------------------------


def run_plugin(tmp_path: Path, files: dict[str, str]) -> dict[str, Any]:
    tests = tmp_path / "t"
    write_tests(tests, files)
    out = tmp_path / "outcomes.json"
    done = subprocess.run(
        [sys.executable, "-I", "-B", holdout_pytest.__file__, str(tests), str(out)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert out.is_file(), done.stdout + done.stderr
    data: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    assert data["exit_code"] == done.returncode
    return data


def by_name(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["nodeid"].split("::", 1)[1]: t for t in data["tests"]}


def test_runner_records_the_compared_values_and_no_message(tmp_path: Path) -> None:
    data = run_plugin(
        tmp_path,
        {
            "conftest.py": (
                "import pytest\n\n\n@pytest.fixture\ndef broken() -> None:\n"
                "    raise RuntimeError('secret detail from setup')\n"
            ),
            "test_a.py": (
                "import pytest\n\n\n"
                "def test_pass() -> None:\n    assert 1 == 1\n\n\n"
                "def test_compare() -> None:\n"
                "    actual = {'f': -459.6}\n"
                "    assert actual == {'f': -459.7}, 'secret detail from the message'\n\n\n"
                "def test_raises() -> None:\n"
                "    raise ConnectionError('secret detail from the error')\n\n\n"
                "def test_skip() -> None:\n    pytest.skip('no')\n\n\n"
                "@pytest.mark.xfail\ndef test_xfail() -> None:\n    assert False\n\n\n"
                "def test_setup(broken: None) -> None:\n    pass\n\n\n"
                "def test_later_compare() -> None:\n"
                "    assert [1, 2] == [1, 2]\n    assert 'x' != 'x'\n"
            ),
        },
    )
    tests = by_name(data)
    assert data["format"] == "factory-holdout-outcomes/1"
    assert tests["test_pass"] == {"nodeid": "test_a.py::test_pass", "outcome": "passed"}
    compare = tests["test_compare"]
    assert compare["outcome"] == "failed"
    assert (compare["op"], compare["actual"], compare["expected"]) == (
        "==",
        "{'f': -459.6}",
        "{'f': -459.7}",
    )
    assert compare["exception"] == "AssertionError"
    assert tests["test_raises"]["exception"] == "ConnectionError"
    assert "expected" not in tests["test_raises"]
    assert tests["test_skip"]["outcome"] == "skipped"
    assert tests["test_xfail"]["outcome"] == "xfail"
    assert tests["test_setup"]["outcome"] == "error"
    assert tests["test_setup"]["phase"] == "setup"
    assert tests["test_setup"]["exception"] == "RuntimeError"
    assert (tests["test_later_compare"]["actual"], tests["test_later_compare"]["op"]) == (
        "'x'",
        "!=",
    )
    assert "secret detail" not in json.dumps(data)


def test_runner_cuts_long_values_and_reports_collection_errors(tmp_path: Path) -> None:
    data = run_plugin(
        tmp_path,
        {
            "test_long.py": "def test_long() -> None:\n    assert 'a' * 500 == 'b'\n",
            "test_broken.py": "import no_such_module_here\n\n\ndef test_x() -> None:\n    pass\n",
        },
    )
    actual = by_name(data)["test_long"]["actual"]
    assert len(actual) == holdout_pytest.MAX_VALUE
    assert actual.endswith("...")
    assert data["collect_errors"] == [{"nodeid": "test_broken.py"}]
    assert "no_such_module_here" not in json.dumps(data)


# --- results per scenario -----------------------------------------------------------------


def _map(**entries: tuple[list[str], list[tuple[str, str]]]) -> dict[str, HsMapEntry]:
    return {k.replace("_", "-"): HsMapEntry(tuple(a), tuple(t)) for k, (a, t) in entries.items()}


def test_a_scenario_passes_only_when_each_of_its_tests_passed() -> None:
    hs_map = _map(
        HS_01=(["AC-001"], [("test_a.py", "test_hs_01_a"), ("test_b.py", "test_hs_01_b")]),
        HS_02=(["AC-002"], [("test_a.py", "test_hs_02_a")]),
        HS_03=(["AC-003"], [("test_a.py", "test_hs_03_missing")]),
        HS_04=(["AC-004"], [("sub/test_c.py", "test_hs_04")]),
    )
    outcomes = {
        "tests": [
            {"nodeid": "test_a.py::test_hs_01_a", "outcome": "passed"},
            {"nodeid": "test_b.py::test_hs_01_b", "outcome": "passed"},
            {"nodeid": "test_a.py::test_hs_02_a[1]", "outcome": "passed"},
            {
                "nodeid": "test_a.py::test_hs_02_a[2]",
                "outcome": "failed",
                "op": "==",
                "expected": "212.0",
                "actual": "211.9",
                "exception": "AssertionError",
            },
            {
                "nodeid": "sub/test_c.py::TestX::test_hs_04",
                "outcome": "error",
                "exception": "ConnectionError",
            },
        ]
    }
    results = scenario_results(outcomes, hs_map)
    assert results == [
        ScenarioResult("HS-01", "passed", "passed", True),
        ScenarioResult("HS-02", "212.0", "211.9", False),
        ScenarioResult("HS-03", "passed", "not run", False),
        ScenarioResult("HS-04", "passed", "error: ConnectionError", False),
    ]
    assert results[1].failure() == {"hs_id": "HS-02", "expected": "212.0", "actual": "211.9"}


def test_values_repeating_scenario_text_are_withheld() -> None:
    hs_map = _map(HS_02=(["AC-003"], [("test_a.py", "test_hs_02")]))
    leaky = "'a rejected input leaves the audit log unchanged'"
    outcomes = {
        "tests": [
            {
                "nodeid": "test_a.py::test_hs_02",
                "outcome": "failed",
                "expected": leaky,
                "actual": "1",
            }
        ]
    }
    [result] = scenario_results(outcomes, hs_map, scenarios=SCENARIO_TEXT)
    assert result == ScenarioResult("HS-02", WITHHELD, "1", False)


def test_load_hs_map_reads_the_writers_format(tmp_path: Path) -> None:
    path = tmp_path / "map.json"
    path.write_text(json.dumps(hs_map_data()))
    hs_map = load_hs_map(path)
    assert hs_map["HS-02"] == HsMapEntry(
        ("AC-003", "AC-004"), (("test_log.py", "test_hs_02_log_kept"),)
    )
    path.write_text(json.dumps({**hs_map_data(), "format": "other/1"}))
    with pytest.raises(HoldoutError, match="is not a"):
        load_hs_map(path)
    path.write_text(json.dumps(hs_map_data(**{"HS-03": {"acs": [], "tests": []}})))
    with pytest.raises(HoldoutError, match="HS-03 needs"):
        load_hs_map(path)
    with pytest.raises(HoldoutError, match="no HS-to-AC map"):
        load_hs_map(tmp_path / "missing.json")


# --- one run ----------------------------------------------------------------------------


def test_run_hidden_scenarios_against_a_staging_server(tmp_path: Path, staging: str) -> None:
    tests = tmp_path / "verifier" / "tests"
    write_tests(tests)
    mp = tmp_path / "verifier" / "map.json"
    mp.write_text(json.dumps(hs_map_data()))
    results_dir = tmp_path / "verifier" / "scenarios" / "abc"
    executor = LocalExecutor()
    results = run_hidden_scenarios(
        tests,
        mp,
        results_dir=results_dir,
        staging_url=staging,
        network="staging-net",
        executor=executor,
        scenarios=SCENARIO_TEXT,
    )
    assert results == [
        ScenarioResult("HS-01", "'-459.7'", "'-459.6'", False),
        ScenarioResult("HS-02", "passed", "passed", True),
    ]
    [run] = executor.runs
    assert (run.network, run.staging_url) == ("staging-net", staging)
    assert (run.runner_dir / RUNNER_FILE).read_bytes() == Path(holdout_pytest.__file__).read_bytes()
    assert (results_dir / OUTCOMES_FILE).is_file()
    assert (results_dir.parent / "abc.log").is_file()


@pytest.mark.parametrize(
    ("output", "outcomes", "match"),
    [
        (ScenarioRunOutput(None, "", timed_out=True), None, "timed out"),
        (ScenarioRunOutput(125, "no such image"), None, "could not start"),
        (ScenarioRunOutput(2, "boom"), None, "wrote no outcomes.json"),
        (ScenarioRunOutput(0, ""), {"format": "x/1", "tests": []}, "is not a"),
    ],
)
def test_a_run_that_cannot_run_is_stuck_permission_not_a_failed_scenario(
    tmp_path: Path, output: ScenarioRunOutput, outcomes: dict[str, Any] | None, match: str
) -> None:
    tests = tmp_path / "tests"
    write_tests(tests)
    mp = tmp_path / "map.json"
    mp.write_text(json.dumps(hs_map_data()))
    with pytest.raises(ScenarioUnavailableError, match=match) as raised:
        run_hidden_scenarios(
            tests,
            mp,
            results_dir=tmp_path / "scenarios" / "x",
            staging_url="http://staging.test",
            network="n",
            executor=FixedExecutor(output, outcomes),
        )
    signal = from_error(raised.value)
    assert signal is not None
    assert signal.code == StopCode.PERMISSION


def test_docker_args_mount_only_the_tests_runner_and_results(tmp_path: Path) -> None:
    run = ScenarioRun(
        tests_dir=tmp_path / "tests",
        runner_dir=tmp_path / "runner",
        results_dir=tmp_path / "scenarios" / "abc",
        image="factory-verifier",
        network="staging-net",
        staging_url="http://staging.test/secret-path",
        timeout_seconds=60,
    )
    args = scenario_docker_args(run, "n1")
    joined = " ".join(args)
    mounts = [args[i + 1] for i, a in enumerate(args) if a == "--mount"]
    assert [m.split("target=")[1] for m in mounts] == [
        "/verifier/tests,readonly",
        "/verifier/runner,readonly",
        "/verifier/results",
    ]
    for forbidden in ("/holdout", "/api-contract", "/workspace", "/pack", "/bundle"):
        assert f"target={forbidden}" not in joined
    assert "staging.test" not in joined
    assert args[args.index("--network") + 1] == "staging-net"
    assert args[args.index("--user") + 1] == "10002:10002"
    assert "--read-only" in args
    assert args[args.index("--cap-drop") + 1] == "ALL"
    env_values = [args[i + 1] for i, a in enumerate(args) if a == "--env"]
    assert "STAGING_URL" in env_values
    assert args[-7:] == [
        "factory-verifier",
        verifier_image.APP_PYTHON,
        "-I",
        "-B",
        "/verifier/runner/holdout_pytest.py",
        "/verifier/tests",
        "/verifier/results/outcomes.json",
    ]


def test_docker_executor_passes_staging_url_by_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen["args"], seen["env"] = args, kwargs["env"]
        return subprocess.CompletedProcess(args, 1, stdout=b"1 failed")

    monkeypatch.setattr(subprocess, "run", fake_run)
    run = ScenarioRun(
        tmp_path, tmp_path, tmp_path, "factory-verifier", "n", "http://staging.test", 30
    )
    out = DockerScenarioExecutor().run(run)
    assert (out.exit_code, out.output) == (1, "1 failed")
    assert seen["env"]["STAGING_URL"] == "http://staging.test"
    assert "http://staging.test" not in " ".join(seen["args"])


# --- config ------------------------------------------------------------------------------


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    target = tmp_path / "pack"
    shutil.copytree(SMOKE / "build-input", target / "build-input")
    shutil.copytree(SMOKE / "holdout", target / "holdout")
    return target


STAGING = {
    "digest_command": "git rev-parse HEAD",
    "steps": [{"name": "build", "command": "true"}],
    "network": "staging-net",
}


def test_network_defaults_to_staging_and_refuses_builder_net(tmp_path: Path, pack: Path) -> None:
    assert scenario_network(make_config(tmp_path, pack)) == "none"
    assert scenario_network(make_config(tmp_path, pack, staging=STAGING)) == "staging-net"
    own = make_config(tmp_path, pack, staging=STAGING, verifier={"network": "verifier-net"})
    assert scenario_network(own) == "verifier-net"
    with pytest.raises(ConfigError, match="builder-net"):
        make_config(tmp_path, pack, verifier={"network": "builder-net"})
    with pytest.raises(ConfigError, match="whitespace"):
        make_config(tmp_path, pack, verifier={"staging_url": "http://a b"})


def test_scenario_labels_are_file_name_segments(tmp_path: Path, pack: Path) -> None:
    config = make_config(tmp_path, pack)
    assert scenarios_dir(config, RUN, "abc123").name == "abc123"
    assert scenario_report_path(config, RUN, "abc").parent.name == "hidden-scenarios"
    for bad in ("", "../x", "a/b", "x" * 65):
        with pytest.raises(HoldoutError, match="label"):
            scenarios_dir(config, RUN, bad)


# --- reopening ---------------------------------------------------------------------------


def _task(key: str, story: str, *acs: str) -> Task:
    return Task(key, key, key, story, None, None, (), tuple(acs), (), (), (), ())


PLAN = JiraPlan(
    epics=(Epic("S-1", "1", "epic"),),
    stories=(
        Story("S-2", "2", "conversion", "S-1"),
        Story("S-5", "5", "validation", "S-1"),
        Story("S-7", "7", "audit log", "S-1"),
        Story("S-9", "9", "other", "S-1"),
    ),
    tasks=(
        _task("S-3", "S-2", "AC-001"),
        _task("S-4", "S-2", "AC-002"),
        _task("S-6", "S-5", "AC-003"),
        _task("S-8", "S-7", "AC-004"),
        _task("S-10", "S-9", "AC-002"),
    ),
)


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
def sf(engine: Engine) -> sessionmaker[Session]:
    factory = sessionmaker(engine)
    with factory() as session, session.begin():
        session.add(RunRow(id=uuid.UUID(RUN)))
        for story in PLAN.stories:
            status = StoryStatus.ESCALATED if story.key == "S-7" else StoryStatus.DONE
            session.add(
                StoryRow(
                    run_id=uuid.UUID(RUN), jira_key=story.key, title=story.summary, status=status
                )
            )
    return factory


def statuses(sf: sessionmaker[Session]) -> dict[str, StoryStatus]:
    with sf() as session:
        return {r.jira_key: r.status for r in session.scalars(select(StoryRow))}


HS_MAP = _map(
    HS_01=(["AC-001"], [("test_conversion.py", "test_hs_01_lowest_value")]),
    HS_02=(["AC-003", "AC-004"], [("test_log.py", "test_hs_02_log_kept")]),
    HS_03=(["AC-099"], [("test_x.py", "test_hs_03")]),
)


def test_stories_for_acs_follows_the_tasks() -> None:
    assert stories_for_acs(PLAN, ["AC-002", "AC-099"]) == (["S-2", "S-9"], ["AC-099"])


def test_failed_scenarios_reopen_their_stories(sf: sessionmaker[Session]) -> None:
    events = Events()
    failed = [
        ScenarioResult("HS-01", "'-459.7'", "'-459.6'", False),
        ScenarioResult("HS-02", "passed", "not run", False),
        ScenarioResult("HS-03", "passed", "passed", True),
    ]
    reopened = reopen_stories(failed, HS_MAP, PLAN, sf, uuid.UUID(RUN), on_event=events)
    assert reopened.ac_ids == ("AC-001", "AC-003", "AC-004")
    assert reopened.stories == ("S-2", "S-5")
    assert reopened.skipped == ("S-7",)
    assert reopened.unmapped_acs == ()
    assert statuses(sf) == {
        "S-2": StoryStatus.NEEDS_REBUILD,
        "S-5": StoryStatus.NEEDS_REBUILD,
        "S-7": StoryStatus.ESCALATED,
        "S-9": StoryStatus.DONE,
    }
    assert events.seen == [
        (REOPENED_EVENT, {"story": "S-2", "hs_ids": ["HS-01"], "ac_ids": ["AC-001"]}),
        (REOPENED_EVENT, {"story": "S-5", "hs_ids": ["HS-02"], "ac_ids": ["AC-003"]}),
    ]
    again = Events()
    assert reopen_stories(failed, HS_MAP, PLAN, sf, uuid.UUID(RUN), on_event=again) == reopened
    assert again.seen == []


def test_reopen_refuses_an_unknown_scenario(sf: sessionmaker[Session]) -> None:
    with pytest.raises(HoldoutError, match="HS-09 is not in"):
        reopen_stories([ScenarioResult("HS-09", "a", "b", False)], HS_MAP, PLAN, sf, uuid.UUID(RUN))
    assert set(statuses(sf).values()) <= {StoryStatus.DONE, StoryStatus.ESCALATED}


# --- stage 7's check ---------------------------------------------------------------------


@pytest.fixture
def ready(tmp_path: Path, pack: Path, staging: str) -> tuple[FactoryConfig, str]:
    config = make_config(tmp_path, pack, staging=STAGING, verifier={"staging_url": staging})
    snapshot_pack(pack, config)
    snapshot_holdout(pack, config)
    write_tests(holdout_tests_dir(config, RUN))
    target = map_path(config, RUN)
    target.write_text(json.dumps(hs_map_data()), encoding="utf-8")
    return config, pack_sha(pack)


def _lock(config: FactoryConfig) -> Path:
    lock = config.runs_dir(RUN) / "tests" / "S-2" / "lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text('{"format": "factory-test-lock/1"}\n', encoding="utf-8")
    # A new rebuild round adds its fix task to the run plan (decision 0137).
    write_run_plan(RunPlan("S", "hash", PLAN), config, RUN)
    return lock


def test_verify_reports_ids_expected_actual_and_reopens(
    ready: tuple[FactoryConfig, str], sf: sessionmaker[Session]
) -> None:
    config, sha = ready
    lock = _lock(config)
    before = lock.read_bytes()
    events = Events()
    executor = LocalExecutor()
    report = verify_hidden_scenarios(
        config, RUN, sha, PLAN, sf, label="abc123", executor=executor, on_event=events
    )
    assert not report.passed
    assert report.failures == [{"hs_id": "HS-01", "expected": "'-459.7'", "actual": "'-459.6'"}]
    assert report.reopened.stories == ("S-2",)
    assert executor.runs[0].network == "staging-net"
    assert statuses(sf)["S-2"] == StoryStatus.NEEDS_REBUILD
    # Decision 0137: one rebuild round, the locked tests reopened by the factory.
    assert not lock.exists()
    assert (lock.parent / "lock-1.superseded.json").read_bytes() == before
    assert report.rebuild is not None and report.rebuild.stories == ("S-2",)
    assert (config.runs_dir(RUN) / "rebuild" / "S-2" / "round-1.json").is_file()
    assert events.kinds() == [
        "tests_reopened",
        REOPENED_EVENT,
        "rebuild_planned",
        SCENARIOS_FAILED_EVENT,
    ]

    saved = json.loads(scenario_report_path(config, RUN, "abc123").read_text(encoding="utf-8"))
    assert saved["format"] == SCENARIO_REPORT_FORMAT
    assert saved["failures"] == report.failures
    for entry in saved["scenarios"]:
        assert set(entry) == {"hs_id", "expected", "actual", "passed"}
    text = json.dumps(saved)
    for words in SCENARIO_TEXT.values():
        assert words not in text
    assert "test_hs_01" not in text  # no test names either

    # Rerun with the same label: the saved report, nothing run again.
    rerun = verify_hidden_scenarios(
        config, RUN, sha, PLAN, sf, label="abc123", executor=FixedExecutor(ScenarioRunOutput(9, ""))
    )
    assert rerun == ScenarioReport.from_json(saved) == report
    # The same report plans the same round again, and nothing more.
    assert rerun.rebuild is not None and rerun.rebuild.rounds == report.rebuild.rounds
    assert sorted(p.name for p in (config.runs_dir(RUN) / "rebuild" / "S-2").iterdir()) == [
        "round-1.json"
    ]


def test_verify_all_passed_reopens_nothing(
    ready: tuple[FactoryConfig, str], sf: sessionmaker[Session]
) -> None:
    config, sha = ready
    outcomes = {
        "format": "factory-holdout-outcomes/1",
        "tests": [
            {"nodeid": "test_conversion.py::test_hs_01_lowest_value", "outcome": "passed"},
            {"nodeid": "test_log.py::test_hs_02_log_kept[1]", "outcome": "passed"},
        ],
    }
    events = Events()
    report = verify_hidden_scenarios(
        config,
        RUN,
        sha,
        PLAN,
        sf,
        label="d1",
        executor=FixedExecutor(ScenarioRunOutput(0, ""), outcomes),
        on_event=events,
    )
    assert report.passed
    assert report.failures == []
    assert report.reopened.stories == ()
    assert events.seen == [(PASSED_EVENT, {"label": "d1"})]
    assert set(statuses(sf).values()) == {StoryStatus.DONE, StoryStatus.ESCALATED}


def test_verify_without_a_staging_url_runs_nothing(
    tmp_path: Path, pack: Path, sf: sessionmaker[Session]
) -> None:
    config = make_config(tmp_path, pack, staging=STAGING)
    executor = FixedExecutor(ScenarioRunOutput(0, ""))
    with pytest.raises(ScenarioUnavailableError, match="staging_url") as raised:
        verify_hidden_scenarios(config, RUN, "a" * 64, PLAN, sf, label="x", executor=executor)
    assert executor.calls == 0
    assert raised.value.stop_code == StopCode.PERMISSION
    assert not scenario_report_path(config, RUN, "x").exists()


def test_without_reopen_the_failures_are_reported_and_no_story_changes(
    ready: tuple[FactoryConfig, str], sf: sessionmaker[Session]
) -> None:
    """Decision 0132: failed scenarios go to the release gate; the owner reopens there."""
    config, sha = ready
    before = statuses(sf)["S-2"]
    events = Events()
    report = verify_hidden_scenarios(
        config,
        RUN,
        sha,
        PLAN,
        sf,
        label="noreopen",
        executor=LocalExecutor(),
        on_event=events,
        reopen=False,
    )
    assert not report.passed
    assert report.failures == [{"hs_id": "HS-01", "expected": "'-459.7'", "actual": "'-459.6'"}]
    assert report.reopened.stories == ()
    assert statuses(sf)["S-2"] == before
    assert REOPENED_EVENT not in events.kinds()
