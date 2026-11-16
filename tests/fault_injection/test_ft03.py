"""FT-03 on the smoke pack: the acceptance criteria document is missing (readiness check).

Pack definition (``factory-tests/FT-03.md``): delete ``build-input/03-acceptance-criteria.md``
from the pack copy. ``factory check`` fails with ``ReadinessError`` naming the missing
file, and the factory does not start building.
"""

from __future__ import annotations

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
from test_e2e_smoke import SmokeExecutor, run_to_end

from factory.checks import ReadinessError, check_pack

MISSING = "build-input/03-acceptance-criteria.md"


@pytest.fixture
def faulted(pack: Path) -> Path:
    (pack / MISSING).unlink()
    return pack


def test_ft03_check_names_the_missing_acceptance_criteria_file(
    faulted: Path, tmp_path: Path
) -> None:
    config, config_path = fault_config(tmp_path, faulted)

    with pytest.raises(ReadinessError) as caught:
        check_pack(faulted, config)
    assert caught.value.problems[0] == f"Missing required document: {MISSING}"

    out = factory_check(faulted, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems[0] == f"Missing required document: {MISSING}"


def test_ft03_run_stops_at_readiness_without_building_or_escalating(
    faulted: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    config, _ = fault_config(tmp_path, faulted)
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)
    assert_nothing_built(factory, config, engine, state, run_id)
