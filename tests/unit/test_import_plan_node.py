"""Stage 3: the Jira plan import (E3-S1-T1, decision 0060).

Each test runs the real node on a copy of the smoke pack in ``tmp_path``, with an
in-memory SQLite database, a temporary workspace, and a local app repository.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from factory.config import FactoryConfig, load_config
from factory.db import metadata
from factory.db.models import (
    Escalation,
    EscalationStatus,
    Risk,
    Run,
    RunStatus,
    StopCode,
    StoryStatus,
    TaskStatus,
)
from factory.db.models import Story as StoryRow
from factory.db.models import Task as TaskRow
from factory.escalation.stop_codes import EscalationRequest, escalation_id
from factory.graph.builder import compile_graph
from factory.graph.nodes import (
    DRIFT_ESCALATED_EVENT,
    NODES,
    PLAN_IMPORT_FAILED_EVENT,
    PLAN_IMPORTED_EVENT,
    Node,
    make_import_plan_node,
)
from factory.graph.state import RunState, new_run_state
from factory.graph.worktree import ensure_app_clone
from factory.jira import importer
from factory.jira.importer import (
    APP_PLAN_PATH,
    JiraPlanChangedError,
    PlanImportError,
    RunPlan,
    drift_escalation_id,
    import_plan,
    other_runs_in_history,
    persist_plan,
    plan_path,
    read_run_plan,
    recording_hash,
    render_plan_markdown,
)
from factory.spec import build_spec_index

SMOKE = Path(__file__).resolve().parents[1] / "fixtures" / "smoke-pack"
PACK_PARTS = ("build-input", "jira")
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}
STORY, CONVERT, AUDIT = "SMOKE-2", "SMOKE-3", "SMOKE-4"
ACS = "03-acceptance-criteria.md"

Events = list[tuple[str, str, dict[str, Any]]]


# --- fixtures ----------------------------------------------------------------------------


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_bytes().decode("utf-8")
    assert text.count(old) == 1, old
    path.write_bytes(text.replace(old, new).encode("utf-8"))


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    out = tmp_path / "pack"
    for part in PACK_PARTS:
        shutil.copytree(SMOKE / part, out / part)
    return out


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    source = tmp_path / "app-source"
    source.mkdir()
    (source / "pyproject.toml").write_bytes(b'[project]\nname = "tempconv"\n')
    _git(source, "init", "--quiet", "--initial-branch=main")
    _git(source, "add", "pyproject.toml")
    _git(source, "commit", "-qm", "init")
    data = yaml.safe_load((SMOKE / "smoke-factory.yaml").read_text(encoding="utf-8"))
    data["pack_path"] = str(pack)
    data["jira"]["recording_dir"] = str(pack / "jira")
    data["workspace_root"] = str(tmp_path / "ws")
    data["app_repo"] = str(source)
    path = tmp_path / "factory.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_config(path, environ=ENV)


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
def run_id(session_factory: sessionmaker[Session]) -> str:
    ident = uuid.uuid4()
    with session_factory() as session, session.begin():
        session.add(Run(id=ident, status=RunStatus.RUNNING))
    return str(ident)


def _state(run_id: str) -> RunState:
    return {**new_run_state(run_id), "status": "running", "stage": "spec_index"}


def _node(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    events: Events | None = None,
    requests: list[EscalationRequest] | None = None,
) -> Node:
    def on_event(kind: str, message: str, data: dict[str, Any]) -> None:
        if events is not None:
            events.append((kind, message, data))

    return make_import_plan_node(
        config,
        session_factory,
        on_escalation=requests.append if requests is not None else None,
        on_event=on_event,
    )


def _tasks(engine: Engine) -> dict[str, TaskRow]:
    with Session(engine) as session:
        return {row.jira_key: row for row in session.scalars(select(TaskRow))}


def _escalations(engine: Engine) -> list[Escalation]:
    with Session(engine) as session:
        return list(session.scalars(select(Escalation)))


def _count(engine: Engine, model: type[Any]) -> int:
    with Session(engine) as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _cite_br_09(pack: Path) -> None:
    """SMOKE-4 now also cites BR-09, which the pack does not define: SMOKE-4 drifts."""
    page = pack / "jira" / "search-jql-page-1.json"
    data = json.loads(page.read_bytes())
    (issue,) = [i for i in data["issues"] if i["key"] == AUDIT]
    assert issue["fields"]["customfield_10104"] == ["BR-03"]  # the BR IDs field
    issue["fields"]["customfield_10104"] = ["BR-03", "BR-09"]
    page.write_bytes(json.dumps(data, indent=2).encode("utf-8"))


def _add_ac_005(pack: Path) -> None:
    """The pack gains AC-005, which no task cites: AC-005 drifts."""
    _edit(
        pack / "build-input" / ACS,
        "| AC-004 |",
        "| AC-005 | Converting 0 °C returns 32.0 °F. | BR-01 |\n| AC-004 |",
    )


# --- import_plan -------------------------------------------------------------------------


def test_import_plan_maps_jira_levels_and_finds_no_drift(config: FactoryConfig) -> None:
    run_plan = import_plan(config.jira.recording_dir, build_spec_index(config.pack_path), config)
    plan = run_plan.plan
    assert [e.key for e in plan.epics] == ["SMOKE-1"]
    assert [(s.key, s.epic_key) for s in plan.stories] == [(STORY, "SMOKE-1")]
    assert [(t.key, t.story_key, t.risk) for t in plan.tasks] == [
        (CONVERT, STORY, "low"),
        (AUDIT, STORY, "high"),
    ]
    assert plan.tasks[1].depends_on == (CONVERT,)
    assert run_plan.findings == ()
    assert run_plan.project_key == "SMOKE"
    assert run_plan.jira_file_hash == recording_hash(config.jira.recording_dir)


def test_run_plan_json_round_trips(config: FactoryConfig) -> None:
    _add_ac_005(config.pack_path)
    run_plan = import_plan(config.jira.recording_dir, build_spec_index(config.pack_path), config)
    assert run_plan.findings
    again = RunPlan.from_json(json.loads(json.dumps(run_plan.to_json())))
    assert again == run_plan
    # With a rebuild round's fix task (decision 0137), and from a file written before
    # the ``rebuild`` list existed.
    fix = replace(run_plan.plan.tasks[0], key="SMOKE-2-R1", id="rebuild-1")
    rebuilt = run_plan.with_rebuild_task(fix)
    assert rebuilt.with_rebuild_task(fix) is rebuilt
    assert RunPlan.from_json(json.loads(json.dumps(rebuilt.to_json()))) == rebuilt
    older = {k: v for k, v in run_plan.to_json().items() if k != "rebuild"}
    assert RunPlan.from_json(older).rebuild == ()


def test_import_plan_refuses_a_plan_that_fails_a_check(config: FactoryConfig) -> None:
    # AC-004 now cites BR-02 as well, which SMOKE-4's BR IDs miss: a plan fault.
    _edit(
        config.pack_path / "build-input" / ACS,
        "two lines, each `<input>\\t<result>`. | BR-03 |",
        "two lines, each `<input>\\t<result>`. | BR-02, BR-03 |",
    )
    with pytest.raises(PlanImportError) as caught:
        import_plan(config.jira.recording_dir, build_spec_index(config.pack_path), config)
    assert caught.value.problems == [f"{AUDIT}: BR IDs miss BR-02, which its ACs cite in the pack"]


def test_recording_hash_changes_with_any_file(tmp_path: Path, pack: Path) -> None:
    folder = pack / "jira"
    before = recording_hash(folder)
    assert recording_hash(folder) == before
    (folder / "extra.json").write_bytes(b"{}")
    added = recording_hash(folder)
    assert added != before
    # A rename that keeps the file order: only the path itself can change the hash.
    (folder / "extra.json").rename(folder / "extra2.json")
    assert recording_hash(folder) not in {before, added}
    with pytest.raises(PlanImportError, match="does not exist"):
        recording_hash(tmp_path / "missing")


# --- the node: plan written, rows created --------------------------------------------------


def test_node_writes_the_plan_rows_and_state(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    events: Events = []
    update = _node(config, session_factory, events)(_state(run_id))

    # plan.json in the run folder
    path = plan_path(config, run_id)
    assert path == config.workspace_root / "runs" / run_id / "plan" / "plan.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format"] == "factory-run-plan/1"
    assert saved["jira_file_hash"] == recording_hash(config.jira.recording_dir)
    assert [t["key"] for t in saved["tasks"]] == [CONVERT, AUDIT]
    assert saved["stories"][0]["task_keys"] == [CONVERT, AUDIT]
    assert saved["drift"] == []
    assert b"\r\n" not in path.read_bytes()

    # rows with Jira keys, risk, and the task data
    with Session(engine) as session:
        run = session.get(Run, uuid.UUID(run_id))
        assert run is not None
        assert run.jira_file_hash == saved["jira_file_hash"]
        story = session.scalars(select(StoryRow)).one()
        assert (story.jira_key, story.epic_jira_key, story.status) == (
            STORY,
            "SMOKE-1",
            StoryStatus.READY,
        )
        assert story.title == "Convert Celsius to Fahrenheit"
    tasks = _tasks(engine)
    assert set(tasks) == {CONVERT, AUDIT}
    assert tasks[CONVERT].risk == Risk.LOW
    assert tasks[AUDIT].risk == Risk.HIGH
    audit = tasks[AUDIT]
    assert audit.status == TaskStatus.PENDING
    assert audit.layer == "core"
    assert audit.files == ["src/tempconv/audit.py", "src/tempconv/convert.py"]
    assert audit.test_ids == ["@AC-004"]
    assert audit.linked_ids == ["AC-004", "BR-03"]
    assert audit.depends_on == [CONVERT]
    assert audit.subtasks[0].startswith("Add AuditLog(path)")

    # state
    assert update["stage"] == "jira_import"
    assert "status" not in update
    assert update.get("stories") == {
        STORY: {"jira_key": STORY, "status": "ready", "task_keys": [CONVERT, AUDIT]}
    }
    assert update.get("tasks", {})[AUDIT] == {
        "jira_key": AUDIT,
        "story_key": STORY,
        "status": "pending",
        "risk": "high",
        "depends_on": [CONVERT],
        "attempts": 0,
    }
    assert update.get("escalations") == {}
    assert _escalations(engine) == []
    assert [kind for kind, _, _ in events] == [PLAN_IMPORTED_EVENT]

    # Jira: every issue To Do
    status = json.loads((config.jira_dir(run_id) / "status.json").read_text(encoding="utf-8"))
    assert {key: entry["status"] for key, entry in status["issues"].items()} == {
        STORY: "To Do",
        CONVERT: "To Do",
        AUDIT: "To Do",
    }


def test_node_commits_the_rendered_plan_in_the_app_clone(
    config: FactoryConfig, session_factory: sessionmaker[Session], run_id: str
) -> None:
    _node(config, session_factory)(_state(run_id))
    app = config.app_dir()
    rendered = (app / APP_PLAN_PATH).read_bytes().decode("utf-8")
    assert rendered == render_plan_markdown(read_run_plan(config, run_id) or _fail(), run_id)
    assert "### SMOKE-2: Convert Celsius to Fahrenheit" in rendered
    assert f"| {AUDIT} | Audit log of conversions | core | high | {CONVERT} |" in rendered
    assert "- Raise ValueError below absolute zero (BR-02)" in rendered
    assert _git(app, "status", "--porcelain") == ""
    assert _git(app, "log", "-1", "--name-only", "--format=%s").split("\n") == [
        f"Plan: import Jira project SMOKE for run {run_id} "
        f"({recording_hash(config.jira.recording_dir)[:12]})",
        "",
        APP_PLAN_PATH,
    ]
    assert _git(app, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_an_app_repo_another_run_built_in_ends_the_run_failed(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    """Decision 0116: run 7 built on run 6's merged code in the same app repo."""
    app = ensure_app_clone(config)
    subject = "Plan: import Jira project SMOKE for run run-6 (9da48c2d1f68)"
    _git(app, "commit", "--allow-empty", "-q", "-m", subject)
    events: Events = []
    update = _node(config, session_factory, events)(_state(run_id))
    assert update == {"stage": "jira_import", "status": "failed"}
    assert _count(engine, TaskRow) == 0
    ((kind, _, data),) = events
    assert kind == PLAN_IMPORT_FAILED_EVENT
    assert "already holds run run-6's plan commit" in data["problems"][0]
    assert not (app / APP_PLAN_PATH).exists()


def test_other_runs_in_history_skips_this_run() -> None:
    subjects = [
        "TLDR-2: merge story/TLDR-2-x",
        "Plan: import Jira project TLDR for run b19a (9da48c2d1f68)",
        "Plan: import Jira project TLDR for run c30f (324abc31982e)",
        "Plan: import Jira project TLDR for run b19a (9da48c2d1f68)",
    ]
    assert other_runs_in_history(subjects, "c30f") == ["b19a"]
    assert other_runs_in_history(subjects[2:3], "c30f") == []


def _fail() -> RunPlan:
    raise AssertionError("no run plan")


def test_rendered_plan_cells_keep_jira_text_as_data(config: FactoryConfig) -> None:
    run_plan = import_plan(config.jira.recording_dir, build_spec_index(config.pack_path), config)
    task = run_plan.plan.tasks[0]
    odd = type(task)(**{**task.__dict__, "summary": "a | b\n## not a heading"})
    plan = type(run_plan.plan)(run_plan.plan.epics, run_plan.plan.stories, (odd,))
    text = render_plan_markdown(RunPlan("SMOKE", "0" * 64, plan), "run")
    assert "| a \\| b ## not a heading |" in text
    assert "\n## not a heading" not in text


# --- drift ---------------------------------------------------------------------------------


def test_task_drift_escalates_that_task_only(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    _cite_br_09(config.pack_path)
    events: Events = []
    requests: list[EscalationRequest] = []
    update = _node(config, session_factory, events, requests)(_state(run_id))

    tasks = _tasks(engine)
    assert tasks[AUDIT].status == TaskStatus.ESCALATED
    assert tasks[CONVERT].status == TaskStatus.PENDING
    (row,) = _escalations(engine)
    ident = drift_escalation_id(run_id, AUDIT)
    assert str(row.id) == ident
    assert row.task_id == tasks[AUDIT].id
    assert row.story_id == tasks[AUDIT].story_id
    assert row.stop_code == StopCode.MISSING_INFO
    assert row.status == EscalationStatus.OPEN
    assert row.ids == ["BR-09"]
    assert row.question == f"{AUDIT}: cites BR-09, which the pack does not define"
    # Not a numbered chain ID, so the task's own chain cannot collide with it.
    assert ident not in {escalation_id(run_id, AUDIT, n) for n in range(1, 5)}

    assert update.get("tasks", {})[AUDIT]["status"] == "escalated"
    assert update.get("tasks", {})[CONVERT]["status"] == "pending"
    assert update.get("escalations") == {
        ident: {
            "id": ident,
            "kind": "escalation",
            "status": "open",
            "stop_code": "STUCK-MISSING-INFO",
            "task_key": AUDIT,
        }
    }
    assert [(r.escalation_id, r.task_key, r.story_key, r.step) for r in requests] == [
        (ident, AUDIT, STORY, "jira_import")
    ]
    assert [kind for kind, _, _ in events] == [DRIFT_ESCALATED_EVENT, PLAN_IMPORTED_EVENT]
    saved = json.loads(plan_path(config, run_id).read_text(encoding="utf-8"))
    assert saved["drift"] == [
        {
            "stop_code": "STUCK-MISSING-INFO",
            "subject": AUDIT,
            "message": "cites BR-09, which the pack does not define",
        }
    ]


def test_uncovered_ac_escalates_the_ac_and_no_task(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    _add_ac_005(config.pack_path)
    requests: list[EscalationRequest] = []
    update = _node(config, session_factory, requests=requests)(_state(run_id))

    assert {t.status for t in _tasks(engine).values()} == {TaskStatus.PENDING}
    (row,) = _escalations(engine)
    ident = drift_escalation_id(run_id, "AC-005")
    assert str(row.id) == ident
    assert (row.task_id, row.story_id) == (None, None)
    assert row.ids == ["AC-005"]
    assert row.question == "AC-005: no task in the plan covers it"
    assert update.get("escalations") == {
        ident: {
            "id": ident,
            "kind": "escalation",
            "status": "open",
            "stop_code": "STUCK-MISSING-INFO",
        }
    }
    assert [(r.task_key, r.story_key, r.details) for r in requests] == [
        ("", "", {"subjects": ["AC-005"]})
    ]
    rendered = (config.app_dir() / APP_PLAN_PATH).read_text(encoding="utf-8")
    assert "- STUCK-MISSING-INFO AC-005: no task in the plan covers it" in rendered


def test_both_drift_kinds_give_one_escalation_each(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    _cite_br_09(config.pack_path)
    _add_ac_005(config.pack_path)
    _node(config, session_factory)(_state(run_id))
    assert sorted(str(r.id) for r in _escalations(engine)) == sorted(
        [drift_escalation_id(run_id, AUDIT), drift_escalation_id(run_id, "AC-005")]
    )
    assert _tasks(engine)[CONVERT].status == TaskStatus.PENDING


# --- repeat-safe ---------------------------------------------------------------------------


def test_rerun_changes_nothing_and_does_not_reload_the_recording(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _cite_br_09(config.pack_path)
    events: Events = []
    requests: list[EscalationRequest] = []
    node = _node(config, session_factory, events, requests)
    first = node(_state(run_id))
    plan_bytes = plan_path(config, run_id).read_bytes()
    changes = (config.jira_dir(run_id) / "changes.jsonl").read_bytes()
    head = _git(config.app_dir(), "rev-parse", "HEAD")
    counts = [_count(engine, m) for m in (StoryRow, TaskRow, Escalation)]

    def refuse(*_args: object, **_kwargs: object) -> RunPlan:
        raise AssertionError("the recording was loaded again")

    monkeypatch.setattr(importer, "import_plan", refuse)
    second = _node(config, session_factory, events, requests)(_state(run_id))

    assert second == first
    assert plan_path(config, run_id).read_bytes() == plan_bytes
    assert (config.jira_dir(run_id) / "changes.jsonl").read_bytes() == changes
    assert _git(config.app_dir(), "rev-parse", "HEAD") == head
    assert [_count(engine, m) for m in (StoryRow, TaskRow, Escalation)] == counts == [1, 2, 1]
    # The drift event is written once; the sink hears the request each run (it is repeat-safe).
    assert [kind for kind, _, _ in events].count(DRIFT_ESCALATED_EVENT) == 1
    assert len(requests) == 2 and requests[0] == requests[1]


def test_rerun_keeps_a_task_status_that_moved_on(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    node = _node(config, session_factory)
    node(_state(run_id))
    with session_factory() as session, session.begin():
        row = session.scalars(select(TaskRow).where(TaskRow.jira_key == CONVERT)).one()
        row.status = TaskStatus.DONE
    update = node(_state(run_id))
    assert _tasks(engine)[CONVERT].status == TaskStatus.DONE
    assert update.get("tasks", {})[CONVERT]["status"] == "done"


def test_a_crash_after_plan_json_is_finished_by_the_rerun(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def crash(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("killed")

    monkeypatch.setattr(importer, "commit_plan_to_app", crash)
    with pytest.raises(RuntimeError, match="killed"):
        _node(config, session_factory)(_state(run_id))
    assert plan_path(config, run_id).is_file()
    assert _count(engine, TaskRow) == 0
    monkeypatch.undo()

    _node(config, session_factory)(_state(run_id))
    assert set(_tasks(engine)) == {CONVERT, AUDIT}
    assert (config.app_dir() / APP_PLAN_PATH).is_file()


def test_a_changed_recording_is_detected(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    node = _node(config, session_factory)
    node(_state(run_id))
    plan_bytes = plan_path(config, run_id).read_bytes()
    field = config.jira.recording_dir / "field.json"
    field.write_bytes(field.read_bytes() + b"\n")

    with pytest.raises(JiraPlanChangedError) as caught:
        node(_state(run_id))
    assert caught.value.run_id == run_id
    assert caught.value.imported != caught.value.now
    assert plan_path(config, run_id).read_bytes() == plan_bytes

    # Without plan.json, the run row's hash still catches it.
    plan_path(config, run_id).unlink()
    with pytest.raises(JiraPlanChangedError):
        node(_state(run_id))
    assert _count(engine, TaskRow) == 2


def test_persist_plan_refuses_a_different_hash(
    config: FactoryConfig, session_factory: sessionmaker[Session], run_id: str
) -> None:
    run_plan = import_plan(config.jira.recording_dir, build_spec_index(config.pack_path), config)
    with session_factory() as session, session.begin():
        run = session.get(Run, uuid.UUID(run_id))
        assert run is not None
        run.jira_file_hash = "f" * 64
        with pytest.raises(JiraPlanChangedError):
            persist_plan(run_plan, run, session)


# --- failure ------------------------------------------------------------------------------


def test_a_plan_that_fails_a_check_ends_the_run_failed(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    _edit(
        config.pack_path / "build-input" / ACS,
        "two lines, each `<input>\\t<result>`. | BR-03 |",
        "two lines, each `<input>\\t<result>`. | BR-02, BR-03 |",
    )
    events: Events = []
    update = _node(config, session_factory, events)(_state(run_id))
    assert update == {"stage": "jira_import", "status": "failed"}
    assert not plan_path(config, run_id).exists()
    assert not config.app_dir().exists()
    assert _count(engine, TaskRow) == 0
    ((kind, _, data),) = events
    assert kind == PLAN_IMPORT_FAILED_EVENT
    assert data["problems"] == [f"{AUDIT}: BR IDs miss BR-02, which its ACs cite in the pack"]


def test_the_stage_graph_runs_the_import_and_stops_on_failure(
    config: FactoryConfig,
    session_factory: sessionmaker[Session],
    engine: Engine,
    run_id: str,
) -> None:
    graph = compile_graph(nodes={**NODES, "jira_import": _node(config, session_factory)})
    final = graph.invoke({**new_run_state(run_id), "status": "running"})
    # Stub stages 4 to 6 build nothing, so the run waits after stage 6 (decision 0093).
    assert final["stage"] == "verify_merge"
    assert set(final["tasks"]) == {CONVERT, AUDIT}
    assert final["stories"][STORY]["task_keys"] == [CONVERT, AUDIT]

    other = str(uuid.uuid4())
    with session_factory() as session, session.begin():
        session.add(Run(id=uuid.UUID(other), status=RunStatus.RUNNING))
    (config.jira.recording_dir / "recording.json").write_bytes(b"{}")
    stopped = graph.invoke({**new_run_state(other), "status": "running"})
    assert (stopped["stage"], stopped["status"]) == ("jira_import", "failed")
    assert stopped["tasks"] == {}
