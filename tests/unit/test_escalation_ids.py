"""A derived escalation ID is never reused for a different stop (decision 0126).

FT-01 run 8: TLDR-19's chain once stopped twice at the test-lock check (IDs numbered 1
and 2). After a repair that path was gone, so the replayed chain's critic stop took
number 2 again, and the harness handed it the answer given to the lock stop.
"""

from __future__ import annotations

from test_context_limit import (  # noqa: F401 (fixtures)
    Run,
    config,
    index,
    pack,
)
from test_record_sink import RUN_ID
from test_rpi_chain import FAILED, KEY, scripts

from factory.config import FactoryConfig
from factory.db.models import StopCode
from factory.escalation.stop_codes import escalation_id
from factory.spec import SpecIndex

RETRY = StopCode.RETRY_LIMIT.value


def _escalated(run: Run) -> str:
    final = run.start()
    assert final["status"] == "escalated" and final["stop_code"] == RETRY
    (request,) = run.requests
    return request.escalation_id


def test_without_a_lookup_the_first_stop_takes_number_1(
    config: FactoryConfig, index: SpecIndex
) -> None:
    run = Run(config, index, scripts(research=[FAILED, FAILED, FAILED]))
    assert _escalated(run) == escalation_id(RUN_ID, KEY, 1)


def test_an_id_recorded_for_the_same_stop_code_is_reused(
    config: FactoryConfig, index: SpecIndex
) -> None:
    first = escalation_id(RUN_ID, KEY, 1)
    run = Run(config, index, scripts(research=[FAILED, FAILED, FAILED]))
    run.rebuild(escalation_code=lambda ident: RETRY if ident == first else None)
    assert _escalated(run) == first  # a rerun finds its own escalation and its answer


def test_an_id_recorded_for_another_stop_code_is_skipped(
    config: FactoryConfig, index: SpecIndex
) -> None:
    taken = {
        escalation_id(RUN_ID, KEY, 1): StopCode.POLICY.value,
        escalation_id(RUN_ID, KEY, 2): StopCode.POLICY.value,
    }
    run = Run(config, index, scripts(research=[FAILED, FAILED, FAILED]))
    run.rebuild(escalation_code=taken.get)
    assert _escalated(run) == escalation_id(RUN_ID, KEY, 3)
    assert run.graph.get_state(run.thread).values["escalations"] == 3
