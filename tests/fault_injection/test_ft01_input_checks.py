"""FT-01's final checks on the evidence pack read ACs only (decision 0140).

A BR that no AC names has its own traceability row (``ac: None``, ``no AC``); it is
reported, not counted as an AC.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_ft01_input_pack import ac_results


def row(requirement: str, ac: str | None, result: str) -> dict[str, Any]:
    return {"requirement": requirement, "ac": ac, "result": result}


def test_a_br_with_no_ac_is_listed_and_not_an_ac() -> None:
    rows = [
        row("BR-01", "AC-001", "pass"),
        row("BR-02", "AC-001", "pass"),  # one AC naming two BRs
        row("BR-03", "AC-002", "missing"),
        row("BR-27", None, "no AC"),
    ]
    results, no_ac = ac_results(rows)
    assert results == {"AC-001": "pass", "AC-002": "missing"}
    assert no_ac == ["BR-27"]


def test_an_ac_with_two_results_is_refused() -> None:
    with pytest.raises(AssertionError):
        ac_results([row("BR-01", "AC-001", "pass"), row("BR-02", "AC-001", "fail")])
