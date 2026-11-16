"""FT-08 on the smoke pack: a dependency cycle between two tasks (plan check).

Pack definition (``factory-tests/FT-08.md``): in the Jira recording, add a ``Blocks``
link from task A to task B and one from B to A. ``factory check --jira`` reports the plan
``NOT READY``, naming the cycle; the factory builds neither task until the cycle is
resolved.

The smoke recording already says SMOKE-3 blocks SMOKE-4. The fault adds the link back
(SMOKE-4 blocks SMOKE-3), on both issues, as Jira stores it.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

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
CYCLE = f"Dependency cycle: {CONVERT} -> {AUDIT} -> {CONVERT}"


def add_reverse_block(pack: Path) -> None:
    """Add ``AUDIT blocks CONVERT`` to the recording, on both issues' ``issuelinks``."""
    path = pack / "jira" / PAGE
    data = json.loads(path.read_text(encoding="utf-8"))
    issues: dict[str, dict[str, Any]] = {i["key"]: i for i in data["issues"]}
    convert_links = issues[CONVERT]["fields"]["issuelinks"]
    audit_links = issues[AUDIT]["fields"]["issuelinks"]
    # The existing link 20001: CONVERT holds AUDIT as outward ("blocks"), AUDIT holds
    # CONVERT as inward ("is blocked by"). Swap the sides for the new link.
    [forward_on_convert] = convert_links
    [forward_on_audit] = audit_links
    new_id = "20002"
    on_convert = copy.deepcopy(forward_on_convert)
    on_convert.pop("outwardIssue")
    on_convert["inwardIssue"] = copy.deepcopy(forward_on_convert["outwardIssue"])
    on_audit = copy.deepcopy(forward_on_audit)
    on_audit.pop("inwardIssue")
    on_audit["outwardIssue"] = copy.deepcopy(forward_on_audit["inwardIssue"])
    for link in (on_convert, on_audit):
        link["id"] = new_id
        link["self"] = link["self"].rsplit("/", 1)[0] + f"/{new_id}"
    convert_links.append(on_convert)
    audit_links.append(on_audit)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


@pytest.fixture
def faulted(pack: Path) -> Path:
    add_reverse_block(pack)
    return pack


def test_ft08_check_reports_the_cycle(faulted: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, faulted)
    result = check_jira_plan(faulted, config.jira, config.plan_checks)
    assert CYCLE in result.problems

    out = factory_check(faulted, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems == [CYCLE]


def test_ft08_builds_neither_task_until_the_cycle_is_resolved(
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

    # The owner removes the extra link: the plan is ready and a new run builds both.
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
