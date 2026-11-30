"""Hidden scenarios catch a rule check removed after merge (E4-S2-T3, decision 0089).

The build plan's first idea for FT-11 ("remove a check after merge; the hidden-scenario
verifier fails"). The pack's FT-11 is the kill-and-resume test (``test_ft11.py``), so
this one carries no FT label. On the smoke pack the check is BR-02's: a temperature
below absolute zero is rejected and not logged.

The smoke pack is built and merged in full (stages 0 to 6, scripted agents), with
implementer sessions that write working code. Then, when ``removed`` is set, a commit on
``main`` drops BR-02's check. Staging is a local HTTP server running the code at
``main`` (``GET /convert?c=<celsius>``, ``GET /log``); the staging deploy itself is
E4-S1's and not run here. The holdout writer is a scripted session; its tests run
through the factory's own runner (``holdout_pytest.py``) on the host, in place of the
verifier container.

With the check removed, HS-02 fails with only its ID, expected, and actual; its story is
set to ``needs_rebuild``; and the release stays paused: the report is not passed and no
release issue exists (stage 7's gate is E4-S4's). With the check kept, both scenarios
pass and nothing is reopened.

The rebuild round (E4-S2-T5, decision 0137): after HS-02 fails, the staging stage's update
sends the run back through stage 4 (a new AC-003 test, reviewed and locked), stage 5 (the
fix task ``SMOKE-2-R1``), and stage 6 (a second pull request, ``SMOKE-2-r1``). Staging and
the hidden scenarios then run on the new ``main``: a fix that restores the check passes
HS-02; a fix that only names it in a comment passes its tests, fails HS-02 again, and
escalates ``rebuild_rounds``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_e2e_smoke import (
    APPROVE,
    AUDIT,
    CONVERT,
    ENV,
    PASS,
    SMOKE_TESTS,
    STORY,
    TEST_FILE,
    SmokeExecutor,
    done,
    sessions,
    smoke_config,
    stage_thread,
)
from test_smoke_full_build import (
    FULL_SCRIPTS,
    FullBuildFactory,
    assert_merged,
    build_all,
    compile_full_graph,
    git,
    pre_answer_plan_approvals,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.config import FactoryConfig, load_config
from factory.db.models import Escalation, Event, Role, StopCode, StoryStatus
from factory.db.models import Story as StoryRow
from factory.graph.state import RunState, validate_run_state
from factory.graph.worktree import checkout_commit, commit_file, snapshot_holdout, snapshot_pack
from factory.jira.importer import read_run_plan
from factory.jira.plan_loader import load_plan_from_recording
from factory.observability.events import EventContext, database_event_sink
from factory.release.pr import latest_pr, read_pr
from factory.release.rebuild import (
    REBUILD_LIMIT,
    read_rounds,
    rebuild_escalation_id,
    rebuild_update,
)
from factory.release.verifier import (
    HOLDOUT_TASK,
    OUTCOMES_FILE,
    REOPENED_EVENT,
    ROLE,
    RUNNER_FILE,
    SCENARIOS_FAILED_EVENT,
    ScenarioReport,
    ScenarioRun,
    ScenarioRunOutput,
    holdout_tests_dir,
    read_scenarios,
    run_holdout_writer,
    scenario_report_path,
    verify_hidden_scenarios,
)
from factory.rpi.test_runner import ContainerCommand, ContainerOutput

# --- the app the implementers write ------------------------------------------------------

CHECK = (
    "    if celsius < ABSOLUTE_ZERO_C:\n"
    '        raise ValueError(f"{celsius} is below absolute zero")\n'
)
CONVERT_CODE = (
    "from __future__ import annotations\n\n"
    "from decimal import ROUND_HALF_UP, Decimal\n"
    "from typing import TYPE_CHECKING\n\n"
    "if TYPE_CHECKING:\n"
    "    from tempconv.audit import AuditLog\n\n"
    "ABSOLUTE_ZERO_C = -273.15\n\n\n"
    "def to_fahrenheit(celsius: float, log: AuditLog | None = None) -> float:\n"
    f"{CHECK}"
    "    exact = Decimal(str(celsius)) * 9 / 5 + 32\n"
    '    result = float(exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))\n'
    "    if log is not None:\n"
    "        log.record(celsius, result)\n"
    "    return result\n"
)
AUDIT_CODE = (
    "from pathlib import Path\n\n\n"
    "class AuditLog:\n"
    "    def __init__(self, path: str) -> None:\n"
    "        self.path = Path(path)\n\n"
    "    def record(self, celsius: float, fahrenheit: float) -> None:\n"
    '        with self.path.open("a", encoding="utf-8") as fh:\n'
    '            fh.write(f"{celsius}\\t{fahrenheit}\\n")\n\n'
    "    def lines(self) -> list[str]:\n"
    "        if not self.path.is_file():\n"
    "            return []\n"
    '        return self.path.read_text(encoding="utf-8").splitlines()\n'
)
SCRIPTS: dict[tuple[str, Role, int], Any] = {
    **FULL_SCRIPTS,
    (CONVERT, Role.IMPLEMENTER, 1): FakeSession(
        FULL_SCRIPTS[(CONVERT, Role.IMPLEMENTER, 1)].result,
        edits={"src/tempconv/__init__.py": "", "src/tempconv/convert.py": CONVERT_CODE},
    ),
    (AUDIT, Role.IMPLEMENTER, 1): FakeSession(
        done(), edits={"src/tempconv/audit.py": AUDIT_CODE, "src/tempconv/convert.py": CONVERT_CODE}
    ),
}

#: Staging: the app at ``main`` behind ``GET /convert?c=`` and ``GET /log``.
STAGING_APP = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, sys.argv[1])
from tempconv.audit import AuditLog
from tempconv.convert import to_fahrenheit

LOG = AuditLog(sys.argv[2])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/convert":
            try:
                body = str(to_fahrenheit(float(parse_qs(url.query)["c"][0]), LOG))
            except ValueError:
                body = "rejected"
        elif url.path == "/log":
            body = str(len(LOG.lines()))
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_address[1], flush=True)
server.serve_forever()
"""

# --- the holdout writer's scripted session ------------------------------------------------

HELPER = (
    "import os\nimport urllib.request\n\n\n"
    "def get(path: str) -> str:\n"
    "    with urllib.request.urlopen(os.environ['STAGING_URL'] + path, timeout=5) as r:\n"
    "        return r.read().decode()\n"
)
HOLDOUT_TESTS = {
    "helpers.py": HELPER,
    "test_lowest.py": (
        "from helpers import get\n\n\n"
        "def test_hs_01_lowest_value() -> None:\n"
        "    before = int(get('/log'))\n"
        "    assert get('/convert?c=-273.15') == '-459.7'\n"
        "    assert int(get('/log')) == before + 1\n"
    ),
    "test_refused.py": (
        "from helpers import get\n\n\n"
        "def test_hs_02_refused_value() -> None:\n"
        "    before = get('/log')\n"
        "    assert get('/convert?c=-300') == 'rejected'\n"
        "    assert get('/log') == before\n"
    ),
}
REPORT = {
    "scenarios": [
        {
            "hs_id": "HS-01",
            "ac_ids": ["AC-001", "AC-004"],
            "tests": [{"file": "test_lowest.py", "name": "test_hs_01_lowest_value"}],
        },
        {
            "hs_id": "HS-02",
            "ac_ids": ["AC-003", "AC-004"],
            "tests": [{"file": "test_refused.py", "name": "test_hs_02_refused_value"}],
        },
    ]
}


class LocalExecutor:
    """Runs the copied scenario runner with this interpreter, as the container would."""

    def run(self, run: ScenarioRun) -> ScenarioRunOutput:
        args = [str(run.runner_dir / RUNNER_FILE), str(run.tests_dir)]
        args.append(str(run.results_dir / OUTCOMES_FILE))
        out = subprocess.run(
            [sys.executable, "-I", "-B", *args],
            capture_output=True,
            text=True,
            env={**os.environ, "STAGING_URL": run.staging_url},
            check=False,
            timeout=120,
        )
        return ScenarioRunOutput(out.returncode, out.stdout + out.stderr)


@pytest.fixture
def servers() -> Iterator[list[subprocess.Popen[str]]]:
    started: list[subprocess.Popen[str]] = []
    yield started
    for proc in started:
        proc.kill()
        proc.wait(timeout=10)


def start_staging(tmp_path: Path, src: Path, servers: list[subprocess.Popen[str]]) -> str:
    script = tmp_path / "staging_app.py"
    script.write_text(STAGING_APP, encoding="utf-8", newline="\n")
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", str(script), str(src), str(tmp_path / "staging-audit.log")],
        stdout=subprocess.PIPE,
        text=True,
    )
    servers.append(proc)
    assert proc.stdout is not None
    return f"http://127.0.0.1:{int(proc.stdout.readline())}"


def with_staging_url(tmp_path: Path, url: str) -> FactoryConfig:
    path = tmp_path / "factory.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["verifier"] = {**(data.get("verifier") or {}), "staging_url": url}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


class CheckAwareExecutor(SmokeExecutor):
    """The smoke executor, except that AC-003's tests pass only when ``convert.py`` names
    BR-02's check ("below absolute zero"), as a real test of the refusal would.

    So a story whose check was removed on ``main`` fails AC-003 there (the rebuild task's
    first test run), and a fix that only mentions the check in a comment passes its tests
    while the hidden scenario still fails.
    """

    def run(self, command: ContainerCommand) -> ContainerOutput:
        out = super().run(command)
        prefix = "PYTHONPATH=src python -m pytest "
        if not command.script.startswith(prefix) or " -k " not in command.script:
            return out
        if command.script.rsplit(" -k ", 1)[1] != "ac_003__":
            return out
        worktree = next(m.source for m in command.mounts if m.target == "/workspace")
        code = worktree / "src/tempconv/convert.py"
        if code.is_file() and "below absolute zero" in code.read_text(encoding="utf-8"):
            return ContainerOutput(0, "1 passed in 0.01s\n")
        return ContainerOutput(
            1, "FAILED tests/test_tempconv.py::test_ac_003__x - AssertionError\n"
        )


def build_and_merge(
    tmp_path: Path, engine: Engine, scripts: dict[tuple[str, Role, int], Any]
) -> tuple[FullBuildFactory, str, RunState]:
    """The smoke pack built and merged in full (stages 0 to 6, scripted agents)."""
    config = smoke_config(tmp_path)
    factory = FullBuildFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=CheckAwareExecutor(),
        checkpointer=InMemorySaver(),
        scripts=scripts,
    )
    run_id = str(uuid.uuid4())
    pre_answer_plan_approvals(config, run_id, AUDIT)
    state = build_all(factory, run_id)
    assert_merged(factory, engine, state, run_id)
    return factory, run_id, state


def remove_check(config: FactoryConfig) -> None:
    """A commit on ``main`` that drops BR-02's check."""
    app = config.app_dir()
    text = (app / CONVERT_FILE).read_text(encoding="utf-8")
    assert CHECK in text
    (app / CONVERT_FILE).write_bytes(text.replace(CHECK, "").encode("utf-8"))
    assert commit_file(app, CONVERT_FILE, "convert: simplify") is not None


def check_scenarios(
    tmp_path: Path,
    config: FactoryConfig,
    sf: sessionmaker[Session],
    run_id: str,
    servers: list[subprocess.Popen[str]],
    number: int,
) -> tuple[ScenarioReport, str]:
    """Stage 7's check on the current ``main``: a staging server running it, the holdout
    writer (its saved result is reused after the first time), then the hidden scenarios
    under the label of ``main``'s commit. Returns the report and that commit."""
    app = config.app_dir()
    main = git(app, "rev-parse", config.app_default_branch)
    checkout = checkout_commit(app, tmp_path / f"staging-checkout-{number}", main)
    config = with_staging_url(tmp_path, start_staging(tmp_path, checkout / "src", servers))
    pack = config.pack_path
    sha = snapshot_pack(pack, config).name
    snapshot_holdout(pack, config)
    writer = FakeAgentRunner(
        {(HOLDOUT_TASK, ROLE, 1): FakeSession(done(REPORT), edits=HOLDOUT_TESTS)},
        workdir=holdout_tests_dir(config, run_id),
    )
    written = run_holdout_writer(run_id, sha, config, runner=writer)
    assert written.status == "ok", written.problems
    report = verify_hidden_scenarios(
        config,
        run_id,
        sha,
        load_plan_from_recording(config.jira),
        sf,
        label=main[:12],
        executor=LocalExecutor(),
        on_event=database_event_sink(sf, EventContext(uuid.UUID(run_id), None)),
    )
    return report, main


@pytest.mark.parametrize("removed", [True, False], ids=["check-removed", "check-kept"])
def test_hidden_scenarios_catch_a_check_removed_after_merge(
    removed: bool,
    tmp_path: Path,
    engine: Engine,
    servers: list[subprocess.Popen[str]],
    no_network: None,
    no_model_calls: None,
) -> None:
    factory, run_id, _state = build_and_merge(tmp_path, engine, SCRIPTS)
    config, sf = factory.config, factory.session_factory
    if removed:
        remove_check(config)
    report, main = check_scenarios(tmp_path, config, sf, run_id, servers, 1)

    with Session(engine) as session:
        story = session.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        kinds = list(session.scalars(select(Event.kind)))
    assert story is not None
    saved = json.loads(scenario_report_path(config, run_id, main[:12]).read_text("utf-8"))
    text = json.dumps(saved)
    for words in read_scenarios(config.pack_path / "holdout" / "hidden-scenarios.md").values():
        assert words not in text
    assert "test_hs_0" not in text
    assert [r.hs_id for r in report.results] == ["HS-01", "HS-02"]
    if not removed:
        assert report.passed and report.reopened.stories == ()
        assert story.status == StoryStatus.DONE
        assert REOPENED_EVENT not in kinds and SCENARIOS_FAILED_EVENT not in kinds
        return

    # HS-02 caught it: IDs, expected, and actual only; the story is reopened.
    assert not report.passed
    assert report.failures == [{"hs_id": "HS-02", "expected": "'rejected'", "actual": "'-508.0'"}]
    assert [r.hs_id for r in report.results if r.passed] == ["HS-01"]
    assert report.reopened.stories == (STORY,)
    assert story.status == StoryStatus.NEEDS_REBUILD
    assert kinds.count(REOPENED_EVENT) == 1 and kinds.count(SCENARIOS_FAILED_EVENT) == 1
    # The release is paused: nothing past the failed check, no release issue.
    assert saved["failures"] == report.failures
    assert not (config.runs_dir(run_id) / "github" / "releases").exists()


# --- the rebuild round (E4-S2-T5, decision 0137) -----------------------------------------

CONVERT_FILE = "src/tempconv/convert.py"
#: The fix task of the story's first rebuild round.
REBUILD = f"{STORY}-R1"
#: A "fix" that only names the check in a comment: its tests pass, the scenario fails.
COMMENT_ONLY_CODE = CONVERT_CODE.replace(
    CHECK, "    # BR-02: a value below absolute zero is refused by the caller.\n"
)
#: Stage 4's rewrite: a new AC-003 test the current code fails.
REBUILD_TESTS = SMOKE_TESTS + (
    '\n\ndef test_ac_003__rejected_value_is_not_logged() -> None:\n    """@AC-003"""\n'
)
REBUILD_NOTE: dict[str, Any] = {
    "ids": ["AC-003", "AC-004", "BR-02"],
    "sections": [{"file": "04-technical-design.md", "heading": "Conversion"}],
    "code_files": [CONVERT_FILE],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "risks": [],
    "questions": [],
}
REBUILD_PLAN: dict[str, Any] = {
    "steps": [
        {
            "description": "Refuse values below absolute zero again, before logging (BR-02)",
            "files": [CONVERT_FILE],
            "test_ids": ["@AC-003", "@AC-004"],
            "cited_ids": ["AC-003", "AC-004", "BR-02"],
        }
    ],
    "files": [CONVERT_FILE],
    "interfaces": ["to_fahrenheit(celsius: float) -> float"],
    "test_ids": ["@AC-003", "@AC-004"],
}


def rebuild_scripts(fix_code: str) -> dict[tuple[str, Role, int], Any]:
    """The rebuild round's sessions, and only those: stage 4's writer and reviewer, the
    fix task's chain, and stage 6's code review. Each pass makes fresh scripted runners,
    whose attempts count from 1; a finished session run again finds no script."""
    return {
        (STORY, Role.TEST_WRITER, 1): FakeSession(
            done(notes={"summary": "Added an AC-003 test the current code fails."}),
            edits={TEST_FILE: REBUILD_TESTS},
        ),
        (STORY, Role.TEST_REVIEWER, 1): done(APPROVE),
        (REBUILD, Role.RESEARCHER, 1): done(REBUILD_NOTE),
        (REBUILD, Role.PLANNER, 1): done(REBUILD_PLAN),
        (REBUILD, Role.CRITIC, 1): done(PASS),
        (REBUILD, Role.IMPLEMENTER, 1): FakeSession(done(), edits={CONVERT_FILE: fix_code}),
        (STORY, Role.CODE_REVIEWER, 1): done({"findings": []}),
    }


@pytest.mark.parametrize("fix", ["restores-check", "comment-only"])
def test_a_failed_scenario_rebuilds_its_story_once(
    fix: str,
    tmp_path: Path,
    engine: Engine,
    servers: list[subprocess.Popen[str]],
    no_network: None,
    no_model_calls: None,
) -> None:
    fix_code = CONVERT_CODE if fix == "restores-check" else COMMENT_ONLY_CODE
    factory, run_id, state = build_and_merge(tmp_path, engine, SCRIPTS)
    factory.scripts = rebuild_scripts(fix_code)
    config, sf = factory.config, factory.session_factory
    pre_answer_plan_approvals(config, run_id, REBUILD)  # AC-004's task is high risk
    remove_check(config)
    built = len(sessions(factory))

    # Stage 7: HS-02 fails; one rebuild round for the story, with its fix task.
    first, first_main = check_scenarios(tmp_path, config, sf, run_id, servers, 1)
    assert first.failures == [{"hs_id": "HS-02", "expected": "'rejected'", "actual": "'-508.0'"}]
    assert first.rebuild is not None and first.rebuild.stories == (STORY,)
    found = read_rounds(config, run_id, STORY)
    assert [(r.number, r.task_key) for r in found] == [(1, REBUILD)]
    run_plan = read_run_plan(config, run_id)
    assert run_plan is not None and [t.key for t in run_plan.rebuild] == [REBUILD]
    task = run_plan.rebuild[0]
    assert task.ac_ids == ("AC-003", "AC-004") and task.risk == "high"

    # The staging stage's update sends the run back to stage 4, then 5 and 6.
    graph = compile_full_graph(factory)
    update = rebuild_update(state, first.rebuild)
    assert update["reopened"] == [STORY] and REBUILD in update["tasks"]
    # As the staging node's own output, so the graph's router picks stage 4.
    graph.update_state(stage_thread(run_id), update, as_node="staging")
    assert graph.get_state(stage_thread(run_id)).next == ("tests",)
    with factory.run_span(run_id):
        graph.invoke(None, stage_thread(run_id))
    state = validate_run_state(dict(graph.get_state(stage_thread(run_id)).values))

    # Tests first (writer, fresh reviewer, lock), then the fix, then a second review.
    assert sessions(factory)[built:] == [
        (STORY, Role.TEST_WRITER, "moderate"),
        (STORY, Role.TEST_REVIEWER, "strong"),
        (REBUILD, Role.RESEARCHER, "moderate"),
        (REBUILD, Role.PLANNER, "moderate"),
        (REBUILD, Role.CRITIC, "strong"),
        (REBUILD, Role.IMPLEMENTER, "cheap"),
        (STORY, Role.CODE_REVIEWER, "moderate"),
    ]
    tests_dir = config.story_tests_dir(run_id, STORY)
    assert (tests_dir / "lock.json").is_file() and (tests_dir / "lock-1.superseded.json").is_file()
    assert json.loads((tests_dir / "result-2.json").read_text("utf-8"))["status"] == "written"
    rpi = config.rpi_dir(run_id, STORY, REBUILD)
    assert json.loads((rpi / "tests-baseline.json").read_text("utf-8"))["passed"] is False
    bundle = json.loads(
        (config.bundles_dir(run_id, STORY) / f"{REBUILD}.research.json").read_text("utf-8")
    )
    assert bundle["rebuild"] == {
        "round": 1,
        "acs": [
            {"id": "AC-003", "category": "wrong output"},
            {"id": "AC-004", "category": "wrong output"},
        ],
    }
    bundle_text = json.dumps(bundle)
    assert "HS-0" not in bundle_text and "508" not in bundle_text
    for words in read_scenarios(config.pack_path / "holdout" / "hidden-scenarios.md").values():
        assert words not in bundle_text

    # Merged again, through the round's own pull request on a new branch from main.
    assert state["stories"][STORY]["status"] == "done"
    assert state["tasks"][REBUILD]["status"] == "done"
    pr = read_pr(config, run_id, f"{STORY}-r1")
    assert pr is not None and pr["merged"] is True and str(pr["head"]).endswith("-r1")
    assert pr["gate"]["ok"] is True, pr["gate"]["problems"]
    assert latest_pr(config, run_id, STORY) == pr
    first_pr = read_pr(config, run_id, STORY)
    assert first_pr is not None and first_pr["merge_commit"] != pr["merge_commit"]
    app = config.app_dir()
    assert git(app, "rev-parse", config.app_default_branch) == pr["merge_commit"]
    assert git(app, "merge-base", "--is-ancestor", first_main, pr["merge_commit"]) == ""

    # Staging and the hidden scenarios again, on the new main, under a new label.
    second, second_main = check_scenarios(tmp_path, config, sf, run_id, servers, 2)
    assert second_main != first_main and second.label != first.label
    assert second.rebuild is not None
    with Session(engine) as session:
        story = session.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        rows = list(session.scalars(select(Escalation)))
    assert story is not None
    if fix == "restores-check":
        assert second.passed, second.failures
        assert second.rebuild.rounds == () and second.rebuild.escalations == ()
        assert story.status == StoryStatus.DONE and rows == []
        return

    # The fix passed its tests but not the scenario: no round 2, one escalation.
    assert second.failures == first.failures
    assert second.rebuild.rounds == ()
    assert [e.escalation_id for e in second.rebuild.escalations] == [
        rebuild_escalation_id(run_id, STORY)
    ]
    assert second.rebuild.escalations[0].details["limit"] == REBUILD_LIMIT
    assert story.status == StoryStatus.ESCALATED
    assert [(r.stop_code, r.task_id) for r in rows] == [(StopCode.RETRY_LIMIT, None)]
    assert [r.number for r in read_rounds(config, run_id, STORY)] == [1]
