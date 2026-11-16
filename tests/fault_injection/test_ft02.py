"""FT-02 on the smoke pack: the business rules document is missing (readiness check).

Pack definition (``factory-tests/FT-02.md``): delete ``build-input/02-business-rules.md``
from the pack copy. ``factory check`` fails with ``ReadinessError`` naming the missing
file; the factory does not start building; no escalation issue is created.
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

MISSING = "build-input/02-business-rules.md"


@pytest.fixture
def faulted(pack: Path) -> Path:
    (pack / MISSING).unlink()
    return pack


def test_ft02_check_names_the_missing_business_rules_file(faulted: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, faulted)

    with pytest.raises(ReadinessError) as caught:
        check_pack(faulted, config)
    assert caught.value.problems[0] == f"Missing required document: {MISSING}"

    out = factory_check(faulted, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems[0] == f"Missing required document: {MISSING}"


def test_ft02_run_stops_at_readiness_without_building_or_escalating(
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
