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
from test_e2e_smoke import AUDIT, CONVERT, ENV, STORY, SmokeExecutor, done, smoke_config
from test_smoke_full_build import (
    FULL_SCRIPTS,
    FullBuildFactory,
    assert_merged,
    build_all,
    git,
    pre_answer_plan_approvals,
)

from factory.agents.fake_runner import FakeAgentRunner, FakeSession
from factory.config import FactoryConfig, load_config
from factory.db.models import Event, Role, StoryStatus
from factory.db.models import Story as StoryRow
from factory.graph.worktree import checkout_commit, commit_file, snapshot_holdout, snapshot_pack
from factory.jira.plan_loader import load_plan_from_recording
from factory.observability.events import EventContext, database_event_sink
from factory.release.verifier import (
    HOLDOUT_TASK,
    OUTCOMES_FILE,
    REOPENED_EVENT,
    ROLE,
    RUNNER_FILE,
    SCENARIOS_FAILED_EVENT,
    ScenarioRun,
    ScenarioRunOutput,
    holdout_tests_dir,
    read_scenarios,
    run_holdout_writer,
    scenario_report_path,
    verify_hidden_scenarios,
)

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


@pytest.mark.parametrize("removed", [True, False], ids=["check-removed", "check-kept"])
def test_hidden_scenarios_catch_a_check_removed_after_merge(
    removed: bool,
    tmp_path: Path,
    engine: Engine,
    servers: list[subprocess.Popen[str]],
    no_network: None,
    no_model_calls: None,
) -> None:
    config = smoke_config(tmp_path)
    sf = sessionmaker(engine)
    factory = FullBuildFactory(
        config=config,
        session_factory=sf,
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
        scripts=SCRIPTS,
    )
    run_id = str(uuid.uuid4())
    pre_answer_plan_approvals(config, run_id, AUDIT)
    state = build_all(factory, run_id)
    assert_merged(factory, engine, state, run_id)

    # After the merge: BR-02's check is dropped on main.
    app = config.app_dir()
    rel = "src/tempconv/convert.py"
    assert CHECK in (app / rel).read_text(encoding="utf-8")
    if removed:
        text = (app / rel).read_text(encoding="utf-8").replace(CHECK, "")
        (app / rel).write_bytes(text.encode("utf-8"))
        assert commit_file(app, rel, "convert: simplify") is not None
    main = git(app, "rev-parse", config.app_default_branch)
    checkout = checkout_commit(app, tmp_path / "staging-checkout", main)
    config = with_staging_url(tmp_path, start_staging(tmp_path, checkout / "src", servers))

    # Stage 7's check: the holdout writer, then the hidden scenarios on staging.
    pack = config.pack_path
    sha = snapshot_pack(pack, config).name
    snapshot_holdout(pack, config)
    writer = FakeAgentRunner(
        {(HOLDOUT_TASK, ROLE, 1): FakeSession(done(REPORT), edits=HOLDOUT_TESTS)},
        workdir=holdout_tests_dir(config, run_id),
    )
    written = run_holdout_writer(run_id, sha, config, runner=writer)
    assert written.status == "ok", written.problems
    sink = database_event_sink(sf, EventContext(uuid.UUID(run_id), None))
    report = verify_hidden_scenarios(
        config,
        run_id,
        sha,
        load_plan_from_recording(config.jira),
        sf,
        label=main[:12],
        executor=LocalExecutor(),
        on_event=sink,
    )

    with Session(engine) as session:
        story = session.scalar(select(StoryRow).where(StoryRow.jira_key == STORY))
        kinds = list(session.scalars(select(Event.kind)))
    assert story is not None
    saved = json.loads(scenario_report_path(config, run_id, main[:12]).read_text("utf-8"))
    text = json.dumps(saved)
    for words in read_scenarios(pack / "holdout" / "hidden-scenarios.md").values():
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
