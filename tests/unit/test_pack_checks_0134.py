"""The pack checklist and the holdout-to-spec coverage check (decision 0134)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from test_pack_image import make_config_with

from factory.checks.holdout_coverage import (
    COVERAGE_FORMAT,
    CoverageError,
    check_holdout_coverage,
    parse_coverage,
)
from factory.checks.pack_checklist import pack_checklist
from factory.spec import build_spec_index

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "tests" / "fixtures" / "smoke-pack"

RULES_HEAD = "# 02 - Business Rules\n\n## Rules\n\n"
CRITERIA = (
    "# 03 - Acceptance Criteria\n\n| ID | Criterion | BR |\n|---|---|---|\n"
    "| AC-001 | It works. | BR-01 |\n"
)


def _pack(tmp_path: Path, rules: str) -> Path:
    """A pack of two documents (``rules`` and one AC) plus the smoke pack's holdout."""
    pack = tmp_path / "pack"
    (pack / "build-input").mkdir(parents=True)
    (pack / "build-input" / "02-business-rules.md").write_bytes((RULES_HEAD + rules).encode())
    (pack / "build-input" / "03-acceptance-criteria.md").write_bytes(CRITERIA.encode("utf-8"))
    shutil.copytree(SMOKE / "holdout", pack / "holdout")
    return pack


def _codes(tmp_path: Path, rules: str) -> list[tuple[str, str]]:
    index = build_spec_index(_pack(tmp_path, rules))
    return [(w.rule_id, w.code) for w in pack_checklist(index)]


# --- the checklist -------------------------------------------------------------------------


def test_an_env_var_with_only_a_default_is_flagged(tmp_path: Path) -> None:
    rules = "**BR-01** `APP_MAX_AGE` sets the age. The default is `168`.\n"
    assert _codes(tmp_path, rules) == [("BR-01", "env-invalid")]


def test_an_env_var_whose_invalid_value_is_stated_passes(tmp_path: Path) -> None:
    rules = "**BR-01** `APP_MAX_AGE` sets the age; an invalid value is ignored.\n"
    assert _codes(tmp_path, rules) == []


def test_a_download_answered_by_another_rule_that_shares_the_word_passes(tmp_path: Path) -> None:
    rules = (
        "**BR-01** `--update` downloads the zip for each language.\n\n"
        "**BR-02** When a download is not found (404), it is skipped. An entry with an "
        "absolute path is not extracted.\n"
    )
    assert _codes(tmp_path, rules) == []


def test_unanswered_network_archive_and_line_ending_rules_are_flagged(tmp_path: Path) -> None:
    rules = (
        "**BR-01** `--update` downloads the zip for each language and extracts it.\n\n"
        "**BR-02** The tool renders the page.\n"
    )
    assert _codes(tmp_path, rules) == [
        ("BR-01", "network-errors"),
        ("BR-01", "archive-paths"),
        ("BR-02", "line-endings"),
    ]


def test_a_topic_check_warns_once_for_all_its_rules(tmp_path: Path) -> None:
    rules = "**BR-01** It renders names.\n\n**BR-02** It renders examples.\n"
    index = build_spec_index(_pack(tmp_path, rules))
    [warning] = pack_checklist(index)
    assert warning.rule_id == "BR-01, BR-02" and warning.code == "line-endings"


# --- the coverage check ----------------------------------------------------------------------


def _reply(rows: list[dict[str, Any]]) -> str:
    return "```json\n" + json.dumps({"scenarios": rows}) + "\n```"


class Fake:
    """A completer that returns the scripted replies in turn and records the calls."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, str]]] = []

    def __call__(self, model: str, messages: list[dict[str, str]]) -> tuple[str, Mapping[str, Any]]:
        self.calls.append(messages)
        return self.replies.pop(0), {"prompt_tokens": 1000, "completion_tokens": 100}


GOOD = [
    {"id": "HS-01", "status": "covered", "covered_by": ["BR-01"], "missing": ""},
    {"id": "HS-02", "status": "missing", "covered_by": [], "missing": "rejects are not logged"},
]


def test_the_coverage_report_lists_gaps_and_is_saved(tmp_path: Path) -> None:
    config = make_config_with(tmp_path)
    pack = _pack(tmp_path, "**BR-01** A rule.\n")
    fake = Fake(_reply(GOOD))
    report = check_holdout_coverage(config, pack, complete=fake)
    assert [g.hs_id for g in report.gaps] == ["HS-02"]
    assert report.tries == 1 and report.cost_usd > 0
    assert report.path is not None and report.path.parent.name == "holdout-coverage"
    saved = json.loads(report.path.read_text(encoding="utf-8"))
    assert saved["format"] == COVERAGE_FORMAT and len(saved["scenarios"]) == 2
    sent = json.loads(fake.calls[0][1]["content"])
    assert [s["id"] for s in sent["scenarios"]] == ["HS-01", "HS-02"]
    assert {e["id"] for e in sent["specification"]} == {"BR-01", "AC-001"}


def test_an_invalid_answer_is_asked_again_with_its_faults(tmp_path: Path) -> None:
    config = make_config_with(tmp_path)
    pack = _pack(tmp_path, "**BR-01** A rule.\n")
    bad = _reply([{"id": "HS-01", "status": "covered", "covered_by": ["BR-99"], "missing": ""}])
    fake = Fake(bad, _reply(GOOD))
    report = check_holdout_coverage(config, pack, complete=fake, save=False)
    assert report.tries == 2
    faults = json.loads(fake.calls[1][1]["content"])["your_last_answer_was_refused_because"]
    assert any("BR-99" in f for f in faults) and any("HS-02" in f for f in faults)


def test_no_valid_answer_in_the_tries_raises(tmp_path: Path) -> None:
    config = make_config_with(tmp_path)
    pack = _pack(tmp_path, "**BR-01** A rule.\n")
    with pytest.raises(CoverageError, match="no valid answer"):
        check_holdout_coverage(config, pack, complete=Fake("no", "json", "here"), save=False)


def test_a_pack_without_a_holdout_raises(tmp_path: Path) -> None:
    config = make_config_with(tmp_path)
    pack = _pack(tmp_path, "**BR-01** A rule.\n")
    shutil.rmtree(pack / "holdout")
    with pytest.raises(CoverageError, match="no hidden scenarios"):
        check_holdout_coverage(config, pack, complete=Fake(), save=False)


def test_parse_refuses_unknown_scenarios_and_statuses() -> None:
    scenarios = {"HS-01": "x"}
    rows, problems = parse_coverage(
        _reply([{"id": "HS-09", "status": "covered"}, {"id": "HS-01", "status": "maybe"}]),
        scenarios,
        {"BR-01"},
    )
    assert rows == []
    assert any("HS-09" in p for p in problems) and any("maybe" in p for p in problems)
