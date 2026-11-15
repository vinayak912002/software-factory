"""Unit tests for factory.checks.readiness (brief §2; port of validate_pack.py).

Every pack here is synthetic and built in ``tmp_path``. The tests never read a real pack,
and never read any real ``holdout/`` folder.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.checks import ReadinessError, check_pack
from factory.config import FactoryConfig, load_config

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = REPO_ROOT / "factory.yaml.example"
ENV = {
    "LLM_PROXY_URL": "http://localhost:4000",
    "LLM_PROXY_ADMIN_KEY": "admin-key",
    "DATABASE_URL": "postgresql+psycopg://factory:factory@localhost:5432/factory",
}

HS_SECRET = "SECRET-SCENARIO-TEXT"

MANIFEST = """# Manifest

## Project

| Field | Value |
|---|---|
| `project_type` | `new_development` |

## Documents in build-input/

| File | Purpose |
|---|---|
| `00-manifest.md` | This file |
| `20-rules.md` | Business rules |
| `21-criteria.md` | Acceptance criteria |
| `22-test-plan.md` | Test plan |
| `23-release.md` | Release plan |
| `24-policy.md` | Autonomy limits and stop codes |
"""

RULES = """# Rules

Rules run from `BR-01` to `BR-03`.

**BR-01** First rule.
**BR-02** Second rule.
**BR-03** Third rule.
"""

CRITERIA = """# Criteria

| AC | Description | BRs |
|---|---|---|
| AC-001 | First. | BR-01 |
| AC-002 | Second. | BR-02, BR-03 |
"""

TEST_PLAN = """# Test plan

| Test | AC |
|---|---|
| first test | AC-001 |
| second test | AC-001 |
"""

# Matches factory.yaml.example.
POLICY = """# Policy

## Limits

| Parameter | Value |
|---|---|
| `task_budget_usd` | `2.00` |
| `run_hours` | `24` (paused while waiting) |
| `budget_usd` | `150` |
| `budget_stop_pct` | `90` |
| `task_target_minutes` | `45` (guideline only) |
| `reminder_hours` | `0.5` |
| `max_turns.strong` | `20` |
| `max_turns.moderate` | `40` |
| `max_turns.cheap` | `60` |

## Stop codes

| Code | Meaning |
|---|---|
| `STUCK-LIMIT` | A limit of `999` was reached. |
"""

HIDDEN = f"""# Hidden scenarios

| ID | Scenario | ACs |
|---|---|---|
| HS-01 | {HS_SECRET} one | AC-001 |
| HS-02 | {HS_SECRET} two | AC-002 |
"""


@pytest.fixture
def config() -> FactoryConfig:
    return load_config(TEMPLATE, environ=ENV)


def _make_pack(root: Path, **overrides: str | None) -> Path:
    """Write a ready pack; ``overrides`` replace (or, with ``None``, delete) a file by key."""
    files: dict[str, str | None] = {
        "manifest": MANIFEST,
        "rules": RULES,
        "criteria": CRITERIA,
        "test_plan": TEST_PLAN,
        "release": "# Release\n",
        "policy": POLICY,
        "hidden": HIDDEN,
    }
    files.update(overrides)
    paths = {
        "manifest": "build-input/00-manifest.md",
        "rules": "build-input/20-rules.md",
        "criteria": "build-input/21-criteria.md",
        "test_plan": "build-input/22-test-plan.md",
        "release": "build-input/23-release.md",
        "policy": "build-input/24-policy.md",
        "hidden": "holdout/hidden-scenarios.md",
    }
    pack = root / "pack"
    for key, text in files.items():
        if text is None:
            continue
        path = pack / paths[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return pack


def _problems(pack: Path, config: FactoryConfig) -> list[str]:
    with pytest.raises(ReadinessError) as info:
        check_pack(pack, config)
    return info.value.problems


# --- passing ------------------------------------------------------------------------


def test_ready_pack_passes(tmp_path: Path, config: FactoryConfig) -> None:
    check_pack(_make_pack(tmp_path), config)


def test_table_and_heading_definitions_are_accepted(tmp_path: Path, config: FactoryConfig) -> None:
    rules = "# Rules\n\n### BR-01\nFirst.\n\n| BR-02 | Second. |\n| **BR-03** | Third. |\n"
    check_pack(_make_pack(tmp_path, rules=rules), config)


# --- documents ----------------------------------------------------------------------


def test_missing_document_is_reported(tmp_path: Path, config: FactoryConfig) -> None:
    problems = _problems(_make_pack(tmp_path, release=None), config)
    assert problems == ["Missing required document: build-input/23-release.md"]


def test_missing_manifest_is_reported(tmp_path: Path, config: FactoryConfig) -> None:
    problems = _problems(_make_pack(tmp_path, manifest=None), config)
    assert "Missing required document: build-input/00-manifest.md" in problems


def test_missing_pack_folder(tmp_path: Path, config: FactoryConfig) -> None:
    assert _problems(tmp_path / "nowhere", config) == [
        f"Pack folder not found: {tmp_path / 'nowhere'}"
    ]


def test_manifest_entry_outside_build_input_is_rejected(
    tmp_path: Path, config: FactoryConfig
) -> None:
    manifest = MANIFEST + "| `../holdout/hidden-scenarios.md` | Sneaky |\n"
    problems = _problems(_make_pack(tmp_path, manifest=manifest), config)
    assert any("not a path inside build-input/" in p for p in problems)


# --- BR and AC IDs ------------------------------------------------------------------


def test_br_gap_and_duplicate(tmp_path: Path, config: FactoryConfig) -> None:
    rules = "**BR-01** a\n**BR-01** again\n**BR-03** c\n"
    problems = _problems(_make_pack(tmp_path, rules=rules), config)
    assert "Duplicate BR-01 (defined 2 times: 20-rules.md, 20-rules.md)" in problems
    assert "BR ID gap: BR-02 is missing from the business rules" in problems


def test_ac_gap_uses_pack_width(tmp_path: Path, config: FactoryConfig) -> None:
    criteria = "| AC-001 | a | BR-01 |\n| AC-003 | c | BR-02 |\n"
    problems = _problems(_make_pack(tmp_path, criteria=criteria), config)
    assert problems == ["AC ID gap: AC-002 is missing from the acceptance criteria"]


def test_test_plan_references_are_not_definitions(tmp_path: Path, config: FactoryConfig) -> None:
    # TEST_PLAN cites AC-001 twice in its last column; that is not a duplicate definition.
    check_pack(_make_pack(tmp_path), config)


def test_undefined_br_cited_by_criteria(tmp_path: Path, config: FactoryConfig) -> None:
    criteria = CRITERIA + "| AC-003 | Third. | BR-07 |\n"
    problems = _problems(_make_pack(tmp_path, criteria=criteria), config)
    assert problems == ["21-criteria.md cites BR-07, which no document defines"]


def test_no_rules_or_criteria(tmp_path: Path, config: FactoryConfig) -> None:
    problems = _problems(_make_pack(tmp_path, rules="# empty\n", criteria="# empty\n"), config)
    assert "No document in build-input/ defines business rules (BR-xx)" in problems
    assert "No document in build-input/ defines acceptance criteria (AC-xxx)" in problems


# --- HS IDs -------------------------------------------------------------------------


def test_hs_gap_reports_id_only(tmp_path: Path, config: FactoryConfig) -> None:
    hidden = f"| HS-01 | {HS_SECRET} | AC-001 |\n| HS-03 | {HS_SECRET} | AC-002 |\n"
    problems = _problems(_make_pack(tmp_path, hidden=hidden), config)
    assert problems == ["HS ID gap: HS-02 is missing from holdout/hidden-scenarios.md"]
    assert all(HS_SECRET not in p for p in problems)


def test_hs_duplicate_reports_id_only(tmp_path: Path, config: FactoryConfig) -> None:
    hidden = f"| HS-01 | {HS_SECRET} | x |\n| HS-01 | {HS_SECRET} | y |\n"
    problems = _problems(_make_pack(tmp_path, hidden=hidden), config)
    assert len(problems) == 1
    assert problems[0].startswith("Duplicate HS-01")
    assert HS_SECRET not in str(ReadinessError(problems))


def test_missing_holdout(tmp_path: Path, config: FactoryConfig) -> None:
    problems = _problems(_make_pack(tmp_path, hidden=None), config)
    assert problems == ["Missing holdout/hidden-scenarios.md"]


# --- autonomy policy limits ---------------------------------------------------------


def test_limit_mismatch_is_stuck_conflict(tmp_path: Path, config: FactoryConfig) -> None:
    policy = POLICY.replace("| `budget_usd` | `150` |", "| `budget_usd` | `200` |").replace(
        "`max_turns.cheap` | `60`", "`max_turns.cheap` | `61`"
    )
    problems = _problems(_make_pack(tmp_path, policy=policy), config)
    assert problems == [
        "STUCK-CONFLICT: 24-policy.md sets budget_usd = 200, "
        "but factory.yaml limits.budget_usd = 150",
        "STUCK-CONFLICT: 24-policy.md sets max_turns.cheap = 61, "
        "but factory.yaml models.tiers.cheap.max_turns = 60",
    ]


def test_budget_stop_pct_compares_to_ratio(tmp_path: Path, config: FactoryConfig) -> None:
    policy = POLICY.replace("`budget_stop_pct` | `90`", "`budget_stop_pct` | `80`")
    problems = _problems(_make_pack(tmp_path, policy=policy), config)
    assert problems == [
        "STUCK-CONFLICT: 24-policy.md sets budget_stop_pct = 80, "
        "but factory.yaml limits.budget_stop_ratio (x100) = 90"
    ]


def test_unknown_limit_or_tier_is_conflict(tmp_path: Path, config: FactoryConfig) -> None:
    policy = POLICY.replace(
        "## Stop codes", "| `max_turns.huge` | `5` |\n| `coffee_cups` | `3` |\n\n## Stop codes"
    )
    problems = _problems(_make_pack(tmp_path, policy=policy), config)
    assert problems == [
        "STUCK-CONFLICT: 24-policy.md sets limit max_turns.huge = 5, "
        "but factory.yaml has no matching setting",
        "STUCK-CONFLICT: 24-policy.md sets limit coffee_cups = 3, "
        "but factory.yaml has no matching setting",
    ]


def test_no_policy_declared(tmp_path: Path, config: FactoryConfig) -> None:
    manifest = MANIFEST.replace("Autonomy limits and stop codes", "Rules of the road")
    problems = _problems(_make_pack(tmp_path, manifest=manifest), config)
    assert problems == ["00-manifest.md declares no autonomy policy document"]


def test_policy_without_limits_table(tmp_path: Path, config: FactoryConfig) -> None:
    problems = _problems(_make_pack(tmp_path, policy="# Policy\n\nNo table.\n"), config)
    assert problems == ["24-policy.md: no limits table found under a 'Limits' heading"]


# --- collecting -----------------------------------------------------------------------


def test_all_problems_are_collected(tmp_path: Path, config: FactoryConfig) -> None:
    pack = _make_pack(
        tmp_path,
        release=None,
        rules="**BR-01** a\n**BR-03** c\n",
        criteria="| AC-002 | x | BR-09 |\n",
        hidden="| HS-02 | x |\n",
        policy=POLICY.replace("`run_hours` | `24`", "`run_hours` | `12`"),
    )
    problems = _problems(pack, config)
    assert problems == [
        "Missing required document: build-input/23-release.md",
        "BR ID gap: BR-02 is missing from the business rules",
        "AC ID gap: AC-001 is missing from the acceptance criteria",
        "21-criteria.md cites BR-09, which no document defines",
        "HS ID gap: HS-01 is missing from holdout/hidden-scenarios.md",
        "STUCK-CONFLICT: 24-policy.md sets run_hours = 12, but factory.yaml limits.run_hours = 24",
    ]
    message = str(ReadinessError(problems))
    assert message.startswith("Pack is NOT READY:")
    assert all(p in message for p in problems)


def _story_minutes_off(config: FactoryConfig) -> FactoryConfig:
    limits = config.limits.model_copy(update={"story_minutes": None})
    return config.model_copy(update={"limits": limits})


def test_story_minutes_off_is_ready_when_the_pack_sets_none(
    tmp_path: Path, config: FactoryConfig
) -> None:
    check_pack(_make_pack(tmp_path), _story_minutes_off(config))


def test_story_minutes_off_conflicts_with_a_pack_that_sets_it(
    tmp_path: Path, config: FactoryConfig
) -> None:
    row = "| `budget_usd` | `150` |"
    policy = POLICY.replace(row, row + "\n| `story_minutes` | `120` |")
    check_pack(_make_pack(tmp_path, policy=policy), config)  # on and equal: ready
    problems = _problems(_make_pack(tmp_path / "off", policy=policy), _story_minutes_off(config))
    assert problems == [
        "STUCK-CONFLICT: 24-policy.md sets limit story_minutes = 120, "
        "but factory.yaml limits.story_minutes is null (off)"
    ]
