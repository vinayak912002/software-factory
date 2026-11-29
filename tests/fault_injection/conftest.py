"""Shared parts of the smoke-pack fault tests (brief §11.3; E2-S6-T1, decision 0058).

Each ``FT-xx`` test changes a copy of the smoke pack, runs the factory on it, and checks
the stop (code or readiness problem), the issue content, and what happened to the rest of
the work. The faults are the pack's own ``factory-tests/FT-xx.md`` definitions, applied
to the smoke pack.

The factory is the smoke run's :class:`SmokeFactory` (``tests/integration/
test_e2e_smoke.py``): the real stage graph and RPI chains with :class:`FakeAgentRunner`
sessions, a scripted test-runner executor, and SQLite. :class:`FaultFactory` adds the
escalation wiring the smoke run leaves out: the ``escalate`` node's
:class:`EscalationFlow` (row, diagnosis, dry-run issue), the ``attempts`` recorder, and
the recorded answers and decisions a resumed task reads.
"""

from __future__ import annotations

import shutil
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))

from test_e2e_smoke import (
    ENV,
    SMOKE,
    SmokeFactory,
    engine,
    no_model_calls,
    no_network,
    smoke_config,
)

from factory.agents.fake_runner import FakeAgentRunner
from factory.cli import app
from factory.config import FactoryConfig
from factory.db.models import Cost, Escalation
from factory.db.models import Task as TaskRow
from factory.escalation.flow import EscalationFlow
from factory.escalation.questions import QuestionContext
from factory.escalation.resume import RecordedAnswers, database_decision_lookup
from factory.escalation.stop_codes import (
    database_attempt_recorder,
    database_escalation_code_lookup,
)
from factory.graph.state import RunState
from factory.jira.plan_loader import Task, load_plan_from_recording
from factory.observability.events import EventContext, database_event_sink
from factory.records.sink import database_record_sink

__all__ = ["engine", "no_model_calls", "no_network"]  # fixtures for the FT tests

#: The pack folders a fault test copies (``make_recording.py`` and the config stay put).
PACK_PARTS = ("build-input", "holdout", "factory-tests", "jira")


def copy_pack(tmp_path: Path) -> Path:
    """A writable copy of the smoke pack at ``tmp_path/pack``, for one fault."""
    pack = tmp_path / "pack"
    for part in PACK_PARTS:
        shutil.copytree(SMOKE / part, pack / part)
    return pack


def fault_config(
    tmp_path: Path, pack: Path, limits: Mapping[str, Any] | None = None
) -> tuple[FactoryConfig, Path]:
    """The smoke config on ``pack`` (and its ``jira/``), and the ``factory.yaml`` it wrote."""
    config = smoke_config(tmp_path, pack=pack, limits=limits)
    return config, tmp_path / "factory.yaml"


@dataclass(frozen=True)
class CheckOutput:
    exit_code: int
    lines: list[str]

    @property
    def verdict(self) -> str:
        return self.lines[0] if self.lines else ""

    @property
    def problems(self) -> list[str]:
        """The ``- `` lines between the verdict and the drift-findings header."""
        out: list[str] = []
        for line in self.lines[1:]:
            if not line.startswith("- "):
                break
            out.append(line[2:])
        return out


def factory_check(pack: Path, config_path: Path) -> CheckOutput:
    """``factory check <pack> --config <file> --jira <pack>/jira``, as the owner runs it."""
    result = CliRunner().invoke(
        app,
        ["check", str(pack), "--config", str(config_path), "--jira", str(pack / "jira")],
        env=ENV,
    )
    return CheckOutput(result.exit_code, result.stdout.splitlines())


def assert_nothing_built(
    factory: SmokeFactory, config: FactoryConfig, engine: Engine, state: RunState, run_id: str
) -> None:
    """The run stopped at readiness: no task, session, test run, worktree, or issue."""
    assert state["stage"] == "readiness"
    assert state["status"] == "failed"
    assert state["tasks"] == {} and state["stories"] == {}
    assert factory.runners == []
    assert factory.executor.commands == []
    assert not config.worktrees_dir(run_id).exists()
    assert not (config.runs_dir(run_id) / "github").exists()
    with Session(engine) as session:
        for table in (TaskRow, Escalation, Cost):
            assert session.scalar(select(func.count()).select_from(table)) == 0, table


class FaultFactory(SmokeFactory):
    """The smoke factory with escalations wired: each stop leaves a row and an issue."""

    def context_extras(
        self, task: Task, context: EventContext, runner: FakeAgentRunner
    ) -> dict[str, Any]:
        assert context.task_id is not None
        run_uuid = context.run_id
        flow = EscalationFlow(
            self.config,
            self.session_factory,
            QuestionContext(run_uuid, context.story_id, context.task_id),
            load_plan_from_recording(self.config.jira),
            runner,
            record_sink=database_record_sink(self.session_factory),
            on_event=database_event_sink(self.session_factory, context),
        )
        return {
            "on_escalation": flow,
            "on_attempt": database_attempt_recorder(self.session_factory, context.task_id),
            "answers": RecordedAnswers(self.session_factory, run_uuid),
            "decision_lookup": database_decision_lookup(self.session_factory),
            "escalation_code": database_escalation_code_lookup(self.session_factory),
        }


def issue_files(config: FactoryConfig, run_id: str) -> list[Path]:
    folder = config.runs_dir(run_id) / "github" / "issues"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def escalation_rows(engine: Engine) -> list[Escalation]:
    with Session(engine) as session:
        return list(session.scalars(select(Escalation)).all())


def new_run_id() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    return copy_pack(tmp_path)
