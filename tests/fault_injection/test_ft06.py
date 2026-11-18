"""FT-06 on the smoke pack: the autonomy policy conflicts with ``factory.yaml``.

Pack definition (``factory-tests/FT-06.md``): change ``task_budget_usd`` in
``factory.yaml`` to ``0.50`` while the autonomy policy says ``2.00``. ``factory check``
fails with ``STUCK-CONFLICT``, naming both sources; the factory does not start building
until the values are reconciled.

The smoke pack's policy is ``07-autonomy-policy.md`` (the input pack's is
``10-autonomy-policy.md``); it also says ``2.00``.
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

CONFLICT = (
    "STUCK-CONFLICT: 07-autonomy-policy.md sets task_budget_usd = 2.00, "
    "but factory.yaml limits.task_budget_usd = 0.5"
)


def test_ft06_check_reports_the_conflict_naming_both_sources(pack: Path, tmp_path: Path) -> None:
    config, config_path = fault_config(tmp_path, pack, limits={"task_budget_usd": 0.50})

    with pytest.raises(ReadinessError) as caught:
        check_pack(pack, config)
    assert caught.value.problems == [CONFLICT]
    assert "07-autonomy-policy.md" in CONFLICT and "factory.yaml" in CONFLICT

    out = factory_check(pack, config_path)
    assert out.exit_code == 1
    assert out.verdict == "NOT READY"
    assert out.problems == [CONFLICT]


def test_ft06_run_builds_nothing_until_the_values_match(
    pack: Path,
    tmp_path: Path,
    engine: Engine,
    no_network: None,
    no_model_calls: None,
) -> None:
    (tmp_path / "fault").mkdir()
    (tmp_path / "fixed").mkdir()
    config, _ = fault_config(tmp_path / "fault", pack, limits={"task_budget_usd": 0.50})
    factory = FaultFactory(
        config=config,
        session_factory=sessionmaker(engine),
        executor=SmokeExecutor(),
        checkpointer=InMemorySaver(),
    )
    run_id = new_run_id()
    state = run_to_end(factory, run_id)
    assert_nothing_built(factory, config, engine, state, run_id)

    # Reconciled: factory.yaml says 2.00 again, and the check is READY.
    _, fixed_path = fault_config(tmp_path / "fixed", pack, limits={"task_budget_usd": 2.00})
    assert factory_check(pack, fixed_path).lines == ["READY"]
