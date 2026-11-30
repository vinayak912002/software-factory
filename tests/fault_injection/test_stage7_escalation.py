"""The FT-01 input-pack harness escalates a stage-7 stop instead of ending (decision 0139).

The harness itself needs real agents; these tests run its escalation helpers alone, on
SQLite and a dry-run issue file, with no model call and no container.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from conftest import escalation_rows, fault_config, new_run_id
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from test_ft01_input_pack import (
    HOLDOUT_STEP,
    STAGE7_KEY,
    STAGING_STEP,
    Stage7Error,
    open_stage7_escalation,
    record_stage7_answer,
    stage7_escalation_id,
)

from factory.config import FactoryConfig
from factory.db.models import Decision, EscalationKind, EscalationStatus, StopCode
from factory.db.models import Run as RunRow
from factory.escalation.poll import Answer, check_issue
from factory.release.verifier import read_writer_retries, writer_dir


@pytest.fixture
def config(tmp_path: Path, pack: Path) -> FactoryConfig:
    return fault_config(tmp_path, pack)[0]


@pytest.fixture
def run_id(engine: Engine) -> str:
    ident = new_run_id()
    with Session(engine) as db, db.begin():
        db.add(RunRow(id=uuid.UUID(ident)))
    return ident


def answer(config: FactoryConfig, path: Path, text: str) -> Answer:
    issue = json.loads(path.read_text(encoding="utf-8"))
    issue["answer"] = {"author": config.escalation.owner, "body": f"Answer: {text}"}
    issue["state"] = "closed"
    path.write_text(json.dumps(issue, indent=2), encoding="utf-8")
    found = check_issue(path, config, remind=False).answer
    assert found is not None
    return found


def test_a_staging_stop_opens_one_run_level_escalation_and_its_answer_resolves_it(
    config: FactoryConfig, engine: Engine, run_id: str
) -> None:
    sf = sessionmaker(engine)
    stop = Stage7Error(STAGING_STEP, StopCode.PERMISSION, "staging deploy 1 ended failed at build")
    ident, path = open_stage7_escalation(config, sf, run_id, stop)

    assert ident == stage7_escalation_id(run_id, 1)
    (row,) = escalation_rows(engine)
    assert (row.story_id, row.task_id, row.kind) == (None, None, EscalationKind.ESCALATION)
    assert (row.stop_code, row.status) == (StopCode.PERMISSION, EscalationStatus.OPEN)
    assert row.issue_ref == str(path)
    issue = json.loads(path.read_text(encoding="utf-8"))
    assert STAGE7_KEY in issue["title"] and issue["answer"] is None
    assert issue["spec"]["what_was_tried"] == [f"stage 7 (staging): {stop.reason}"]

    # A restarted process that stops again reuses the open row and its issue.
    assert open_stage7_escalation(config, sf, run_id, stop) == (ident, path)
    assert len(escalation_rows(engine)) == 1

    found = answer(config, path, "Started the registry; try again.")
    record_stage7_answer(config, sf, run_id, ident, stop, found)
    record_stage7_answer(config, sf, run_id, ident, stop, found)  # repeat-safe
    (row,) = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
    assert row.answer == "Started the registry; try again."
    with Session(engine) as db:
        (decision,) = db.scalars(select(Decision))
    assert decision.escalation_id == row.id and decision.doc_path is None
    assert decision.title == f"{STAGE7_KEY}: owner's answer (STUCK-PERMISSION)"

    # A later stop is the run's second stage-7 escalation, with its own issue.
    again, second = open_stage7_escalation(config, sf, run_id, stop)
    assert again == stage7_escalation_id(run_id, 2) and second != path
    assert len(escalation_rows(engine)) == 2


def test_a_holdout_stop_answer_sets_the_writers_failed_result_aside(
    config: FactoryConfig, engine: Engine, run_id: str
) -> None:
    sf = sessionmaker(engine)
    work = writer_dir(config, run_id)
    work.mkdir(parents=True)
    for n in (1, 2, 3):
        (work / f"session-{n}.json").write_text(json.dumps({"session": n, "problems": ["p"]}))
    (work / "result.json").write_text(json.dumps({"status": "failed", "sessions": 3}))
    stop = Stage7Error(HOLDOUT_STEP, StopCode.RETRY_LIMIT, "the holdout tests failed 3 time(s)")
    ident, path = open_stage7_escalation(config, sf, run_id, stop)

    found = answer(config, path, "Shorter test names.")
    record_stage7_answer(config, sf, run_id, ident, stop, found)

    assert not (work / "result.json").exists()
    assert (work / "result-1.superseded.json").is_file()
    assert read_writer_retries(config, run_id) == [
        {
            "retry": 1,
            "after_session": 3,
            "answer": "Shorter test names.",
            "author": config.escalation.owner,
        }
    ]
    (row,) = escalation_rows(engine)
    assert row.status == EscalationStatus.RESOLVED
