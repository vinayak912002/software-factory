"""FT-04 on the smoke pack: a BR ID gap in the business rules (readiness check).

Pack definition (``factory-tests/FT-04.md``): in ``build-input/02-business-rules.md``,
rename ``BR-15`` to ``BR-15A``, removing the standard ID pattern and leaving a gap.
``factory check`` fails with ``ReadinessError`` noting the gap; the factory does not start
building.

The smoke pack has three rules, so the fault renames ``BR-02`` to ``BR-02A`` (decision
0075, as decision 0058 applied the pack's faults to the smoke pack).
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
from test_e2e_smoke import SMOKE, SmokeExecutor, run_to_end

from factory.checks import ReadinessError, check_pack

RULES = "build-input/02-business-rules.md"
GAP = "BR ID gap: BR-02 is missing from the business rules"


@pytest.fixture
def faulted(pack: Path) -> Path:
    path = pack / RULES
    text = path.read_bytes()
    assert text.count(b"**BR-02**") == 1
    path.write_bytes(text.replace(b"**BR-02**", b"**BR-02A**"))
    return pack


def test_ft04_check_notes_the_gap(faulted: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, faulted)

    with pytest.raises(ReadinessError) as caught:
        check_pack(faulted, config)
    assert caught.value.problems[0] == GAP

    out = factory_check(faulted, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems[0] == GAP


def test_ft04_run_stops_at_readiness_until_the_id_is_restored(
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

    (faulted / RULES).write_bytes((SMOKE / RULES).read_bytes())
    assert factory_check(faulted, config_path).lines == ["READY"]
