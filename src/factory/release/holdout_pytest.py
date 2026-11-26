"""Runs the holdout tests and writes each test's outcome (E4-S2-T2, decision 0088).

This file runs **inside the verifier container**, under the app-tools Python, which has
pytest but not the factory package. So it imports only the standard library and pytest.
The orchestrator copies it to ``verifier/<run-id>/runner/`` (mounted read-only) and runs::

    python -I -B /verifier/runner/holdout_pytest.py /verifier/tests /verifier/results/outcomes.json

For each test it records the outcome and, when an ``assert`` comparison failed, the two
compared values: the left side is the *actual* value and the right side the *expected*
one (``assert actual == expected``, as the holdout writer's prompt asks). It never records
an exception message, captured output, or a traceback: those may carry anything, and
only a scenario's ID, expected result, and actual result may leave the verifier (§7.9).
The factory checks the values for scenario text again on the host.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

FORMAT = "factory-holdout-outcomes/1"
#: Longest value kept, in characters; longer ones are cut and marked.
MAX_VALUE = 200


def short_repr(value: object) -> str:
    try:
        text = repr(value)
    except Exception as exc:  # a broken __repr__ must not lose the outcome
        text = f"<unprintable {type(value).__name__}: {type(exc).__name__}>"
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 3] + "..."


class OutcomePlugin:
    """Collects one entry per test: ``nodeid``, ``outcome``, and the failed comparison."""

    def __init__(self) -> None:
        self.tests: dict[str, dict[str, Any]] = {}
        self.errors: list[dict[str, str]] = []
        self._current: str | None = None
        self._compare: dict[str, str] | None = None

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Any:
        self._current = item.nodeid
        self._compare = None
        try:
            return (yield)
        finally:
            self._current = None

    def pytest_assertrepr_compare(self, op: str, left: object, right: object) -> None:
        # Called only for a comparison that failed. The first one in a test is kept.
        if self._current is not None and self._compare is None:
            self._compare = {"op": op, "actual": short_repr(left), "expected": short_repr(right)}

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
        report = yield
        entry = self.tests.setdefault(item.nodeid, {"nodeid": item.nodeid, "outcome": "passed"})
        if report.when == "call" and report.failed and self._compare is not None:
            entry.update(self._compare)
            self._compare = None
        if report.failed:
            entry["outcome"] = "failed" if report.when == "call" else "error"
            entry.setdefault("phase", report.when)
            # The exception's class name only, never its message.
            entry.setdefault(
                "exception", call.excinfo.type.__name__ if call.excinfo is not None else "Error"
            )
        elif report.skipped and entry["outcome"] == "passed":
            entry["outcome"] = "skipped"
        if hasattr(report, "wasxfail"):
            entry["outcome"] = "xfail"
        return report

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.errors.append({"nodeid": report.nodeid})


def run(tests_dir: str, outcomes_path: str) -> int:
    plugin = OutcomePlugin()
    code = pytest.main(
        [
            tests_dir,
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            tests_dir,
            "-o",
            "addopts=",
            "--continue-on-collection-errors",
        ],
        plugins=[plugin],
    )
    data = {
        "format": FORMAT,
        "exit_code": int(code),
        "tests": list(plugin.tests.values()),
        "collect_errors": plugin.errors,
    }
    target = Path(outcomes_path)
    temp = target.with_name(f".{target.name}.tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(target)
    return int(code)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.stderr.write("usage: holdout_pytest.py <tests-dir> <outcomes.json>\n")
        raise SystemExit(2)
    raise SystemExit(run(sys.argv[1], sys.argv[2]))
