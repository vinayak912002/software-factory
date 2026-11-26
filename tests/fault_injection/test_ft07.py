"""FT-07 on the smoke pack: a task lists a file outside the codebase roots (plan check).

Pack definition (``factory-tests/FT-07.md``): in the Jira recording, add
``random/notes.txt`` to a task's ``files`` field. The path is not under the pack's
codebase roots and matches no ``plan_checks.allowed_root_files`` glob. Then:

- ``factory check --jira`` reports the plan ``NOT READY``, naming ``random/notes.txt`` and
  the task;
- the factory does not build that task until the Jira plan is corrected.

The smoke pack's codebase roots are ``src/`` and ``tests/`` (``04-technical-design.md``),
and its only allowed root file is ``pyproject.toml``. The fault goes on SMOKE-4. As for
FT-08, a plan that is not ready stops the whole run at readiness, so SMOKE-3 is not built
either (decision 0086).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import (
    FaultFactory,
    assert_nothing_built,
    factory_check,
    fault_config,
    new_run_id,
)
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker
from test_e2e_smoke import AUDIT, CONVERT, SMOKE, SmokeExecutor, run_to_end

from factory.checks import check_jira_plan

PAGE = "search-jql-page-1.json"
FILES_FIELD = "customfield_10102"
STRAY = "random/notes.txt"
PROBLEM = (
    f"{AUDIT}: file {STRAY} is outside the pack's codebase roots (src/, tests/) and matches no "
    "plan_checks.allowed_root_files glob"
)


@pytest.fixture
def faulted(pack: Path) -> Path:
    path = pack / "jira" / PAGE
    data = json.loads(path.read_text(encoding="utf-8"))
    [audit] = [i for i in data["issues"] if i["key"] == AUDIT]
    audit["fields"][FILES_FIELD].append(STRAY)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return pack


def test_ft07_check_names_the_file_and_the_task(faulted: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, faulted)
    result = check_jira_plan(faulted, config.jira, config.plan_checks)
    assert result.problems == (PROBLEM,)

    out = factory_check(faulted, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems == [PROBLEM]


def test_ft07_builds_nothing_until_the_plan_is_corrected(
    faulted: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, config_path = fault_config(tmp_path, faulted)
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)
    assert_nothing_built(factory, config, engine, state, run_id)

    # The owner removes the stray file: the plan is ready and a new run builds both.
    shutil.copy2(SMOKE / "jira" / PAGE, faulted / "jira" / PAGE)
    assert factory_check(faulted, config_path).lines == ["READY"]
    fixed = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    state = run_to_end(fixed, new_run_id())
    assert {k: t["status"] for k, t in state["tasks"].items()} == {
        CONVERT: "done",
        AUDIT: "done",
    }
