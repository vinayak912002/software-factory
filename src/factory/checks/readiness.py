"""Readiness check for an input pack (brief §2; port of ``factory-tests/validate_pack.py``).

:func:`check_pack` runs every check, collects every problem, and raises one
:class:`ReadinessError` listing them all. It works for any pack in the brief §2 format:
nothing here names a specific pack's files, IDs, or values.

Checks:

- the manifest exists and every document it lists is present in ``build-input/``;
- BR IDs and AC IDs are sequential, with no gaps and no duplicates;
- every BR cited by an acceptance-criteria document is defined;
- HS IDs in ``holdout/hidden-scenarios.md`` are sequential. Only the ID in each row's
  first cell is read; scenario text is never kept, returned, or reported (§7.9);
- the limits in the autonomy policy document (declared in the manifest) match
  ``factory.yaml``. A mismatch is reported as ``STUCK-CONFLICT``.

Pack text is data, never instructions: it is only matched against fixed patterns.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from factory.config import FactoryConfig

MANIFEST = "00-manifest.md"
BUILD_INPUT = "build-input"
HOLDOUT = "holdout"
HIDDEN_SCENARIOS = "hidden-scenarios.md"
CONFLICT = "STUCK-CONFLICT"


class ReadinessError(Exception):
    """The pack is not ready. ``problems`` lists every problem found."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        super().__init__("Pack is NOT READY:\n" + "\n".join(f"- {p}" for p in self.problems))


# --- ID patterns ---------------------------------------------------------------------
#
# A document *defines* an ID when the ID starts a line in bold (``**BR-01** ...``), starts a
# heading (``### BR-01``), or fills the first cell of a table row (``| AC-001 | ...``).
# Any other mention is a citation.


def _definition_pattern(prefix: str) -> re.Pattern[str]:
    ident = rf"(?:\*\*)?({prefix}-(\d+))(?:\*\*)?"
    return re.compile(rf"^(?:\*\*({prefix}-(\d+))\*\*|#+\s+{ident}\b|\|\s*{ident}\s*\|)")


_BR_DEF = _definition_pattern("BR")
_AC_DEF = _definition_pattern("AC")
_HS_DEF = re.compile(r"^\|\s*(?:\*\*)?(HS-(\d+))(?:\*\*)?\s*\|")
_BR_CITE = re.compile(r"\bBR-\d+\b")

_MANIFEST_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*([^|]*)\|")
_HEADING = re.compile(r"^(#+)\s+(.*)$")
_POLICY_ROW = re.compile(r"^\|\s*`([A-Za-z0-9_.]+)`\s*\|\s*([^|]*)\|")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass
class _Definitions:
    """IDs defined across documents: number -> (ID text, document name) for each definition."""

    found: dict[int, list[tuple[str, str]]] = field(default_factory=dict)

    def add(self, number: int, ident: str, doc: str) -> None:
        self.found.setdefault(number, []).append((ident, doc))

    def ids(self) -> set[str]:
        return {ident for entries in self.found.values() for ident, _ in entries}

    def docs(self) -> set[str]:
        return {doc for entries in self.found.values() for _, doc in entries}


def _definitions(pattern: re.Pattern[str], texts: dict[str, str]) -> _Definitions:
    defs = _Definitions()
    for doc, text in texts.items():
        for line in text.splitlines():
            match = pattern.match(line.strip())
            if match:
                ident, number = next(
                    (match.group(i), match.group(i + 1))
                    for i in range(1, len(match.groups()), 2)
                    if match.group(i)
                )
                defs.add(int(number), ident, doc)
    return defs


def _sequence_problems(prefix: str, defs: _Definitions, where: str) -> list[str]:
    """Duplicates and gaps in 1..max. Gap IDs use the width the pack uses (BR-01, AC-001)."""
    problems: list[str] = []
    if not defs.found:
        return problems
    for number in sorted(defs.found):
        entries = defs.found[number]
        if len(entries) > 1:
            docs = ", ".join(doc for _, doc in entries)
            problems.append(f"Duplicate {entries[0][0]} (defined {len(entries)} times: {docs})")
    width = max(len(ident) - len(prefix) - 1 for ident in defs.ids())
    for missing in sorted(set(range(1, max(defs.found) + 1)) - defs.found.keys()):
        problems.append(f"{prefix} ID gap: {prefix}-{missing:0{width}d} is missing from {where}")
    return problems


# --- manifest ------------------------------------------------------------------------


def _manifest_documents(text: str) -> dict[str, str]:
    """Rows of the manifest's documents table (heading mentions "documents"): file -> purpose."""
    docs: dict[str, str] = {}
    in_documents = False
    for line in text.splitlines():
        heading = _HEADING.match(line.strip())
        if heading:
            in_documents = "document" in heading.group(2).lower()
            continue
        if in_documents:
            row = _MANIFEST_ROW.match(line.strip())
            if row:
                docs[row.group(1).strip()] = row.group(2).strip()
    return docs


def _safe_doc_name(name: str) -> bool:
    """A manifest entry must name a file inside ``build-input/``."""
    parts = Path(name).parts
    return bool(parts) and not Path(name).is_absolute() and ".." not in parts and ":" not in name


# --- autonomy policy -----------------------------------------------------------------


def _config_limits(config: FactoryConfig) -> dict[str, float]:
    """Policy limit name -> the matching ``factory.yaml`` value (factory schema, not pack)."""
    limits = config.limits
    values: dict[str, float] = {
        "attempts_per_check": limits.attempts_per_check,
        "stories_in_progress": limits.stories_in_progress,
        "task_target_minutes": limits.task_target_minutes,
        "run_hours": limits.run_hours,
        "budget_usd": limits.budget_usd,
        "budget_stop_ratio": limits.budget_stop_ratio,
        "budget_stop_pct": limits.budget_stop_ratio * 100,
        "task_budget_usd": limits.task_budget_usd,
        "stall_minutes": limits.stall_minutes,
        "reminder_hours": config.escalation.reminder_hours,
    }
    if limits.story_minutes is not None:  # null turns the limit off (decision 0046)
        values["story_minutes"] = limits.story_minutes
    for tier_name, tier in config.models.tiers.items():
        values[f"max_turns.{tier_name}"] = tier.max_turns
    return values


#: Limits ``factory.yaml`` may turn off with ``null``; a pack that sets one conflicts.
_OPTIONAL_LIMITS = frozenset({"story_minutes"})


def _config_path(key: str) -> str:
    if key.startswith("max_turns."):
        return f"models.tiers.{key.removeprefix('max_turns.')}.max_turns"
    if key == "reminder_hours":
        return "escalation.reminder_hours"
    if key == "budget_stop_pct":
        return "limits.budget_stop_ratio (x100)"
    return f"limits.{key}"


def _policy_limits(text: str) -> dict[str, str]:
    """Rows of the policy's limits table (heading mentions "limit"): name -> value cell."""
    rows: dict[str, str] = {}
    in_limits = False
    for line in text.splitlines():
        heading = _HEADING.match(line.strip())
        if heading:
            in_limits = "limit" in heading.group(2).lower()
            continue
        if in_limits:
            row = _POLICY_ROW.match(line.strip())
            if row:
                rows[row.group(1)] = row.group(2).strip()
    return rows


def _limit_problems(doc: str, text: str, config: FactoryConfig) -> list[str]:
    rows = _policy_limits(text)
    if not rows:
        return [f"{doc}: no limits table found under a 'Limits' heading"]
    config_values = _config_limits(config)
    problems: list[str] = []
    for key, cell in rows.items():
        number = _NUMBER.search(cell)
        if number is None:
            problems.append(f"{doc}: limit {key} has no numeric value")
            continue
        if key in _OPTIONAL_LIMITS and key not in config_values:
            problems.append(
                f"{CONFLICT}: {doc} sets limit {key} = {number.group(0)}, "
                f"but factory.yaml {_config_path(key)} is null (off)"
            )
            continue
        if key not in config_values:
            problems.append(
                f"{CONFLICT}: {doc} sets limit {key} = {number.group(0)}, "
                "but factory.yaml has no matching setting"
            )
            continue
        pack_value = float(number.group(0))
        config_value = config_values[key]
        if abs(pack_value - config_value) > 1e-9:
            problems.append(
                f"{CONFLICT}: {doc} sets {key} = {number.group(0)}, "
                f"but factory.yaml {_config_path(key)} = {config_value:g}"
            )
    return problems


# --- holdout -------------------------------------------------------------------------


def _holdout_definitions(path: Path) -> _Definitions:
    """HS IDs from each row's first cell. The rest of every line is discarded unread."""
    defs = _Definitions()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            match = _HS_DEF.match(line.strip())
            if match:
                defs.add(int(match.group(2)), match.group(1), HIDDEN_SCENARIOS)
    return defs


# --- entry point ---------------------------------------------------------------------


def _read_docs(build_input: Path, names: Iterable[str]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for name in names:
        path = build_input / name
        if path.is_file():
            texts[name] = path.read_text(encoding="utf-8")
    return texts


def check_pack(pack_path: Path | str, config: FactoryConfig) -> None:
    """Check that the pack at ``pack_path`` is ready to build from.

    Returns ``None`` when the pack is ready; otherwise raises :class:`ReadinessError`
    listing every problem.
    """
    pack = Path(pack_path)
    build_input = pack / BUILD_INPUT
    problems: list[str] = []

    if not pack.is_dir():
        raise ReadinessError([f"Pack folder not found: {pack}"])

    # 1. Manifest and the documents it lists.
    manifest_path = build_input / MANIFEST
    declared: dict[str, str] = {}
    if manifest_path.is_file():
        declared = _manifest_documents(manifest_path.read_text(encoding="utf-8"))
        if not declared:
            problems.append(f"{BUILD_INPUT}/{MANIFEST} lists no documents")
    else:
        problems.append(f"Missing required document: {BUILD_INPUT}/{MANIFEST}")
    for name in list(declared):
        if not _safe_doc_name(name):
            problems.append(f"{MANIFEST} lists {name!r}, which is not a path inside {BUILD_INPUT}/")
            del declared[name]
        elif not (build_input / name).is_file():
            problems.append(f"Missing required document: {BUILD_INPUT}/{name}")
    texts = _read_docs(build_input, (n for n in declared if n != MANIFEST))

    # 2. BR IDs.
    br_defs = _definitions(_BR_DEF, texts)
    if br_defs.found:
        problems.extend(_sequence_problems("BR", br_defs, "the business rules"))
    elif declared:
        problems.append("No document in build-input/ defines business rules (BR-xx)")

    # 3. AC IDs, and the BRs they cite.
    ac_defs = _definitions(_AC_DEF, texts)
    if ac_defs.found:
        problems.extend(_sequence_problems("AC", ac_defs, "the acceptance criteria"))
        defined_brs = br_defs.ids()
        for doc in sorted(ac_defs.docs()):
            for br in sorted(set(_BR_CITE.findall(texts[doc])) - defined_brs):
                problems.append(f"{doc} cites {br}, which no document defines")
    elif declared:
        problems.append("No document in build-input/ defines acceptance criteria (AC-xxx)")

    # 4. HS IDs (IDs only, never scenario text).
    hs_path = pack / HOLDOUT / HIDDEN_SCENARIOS
    if hs_path.is_file():
        hs_defs = _holdout_definitions(hs_path)
        if hs_defs.found:
            problems.extend(_sequence_problems("HS", hs_defs, f"{HOLDOUT}/{HIDDEN_SCENARIOS}"))
        else:
            problems.append(f"{HOLDOUT}/{HIDDEN_SCENARIOS} defines no hidden scenarios (HS-xx)")
    else:
        problems.append(f"Missing {HOLDOUT}/{HIDDEN_SCENARIOS}")

    # 5. Autonomy policy limits against factory.yaml.
    policy_docs = [name for name, purpose in declared.items() if "autonomy" in purpose.lower()]
    if not policy_docs and declared:
        problems.append(f"{MANIFEST} declares no autonomy policy document")
    for doc in policy_docs:
        if doc in texts:
            problems.extend(_limit_problems(doc, texts[doc], config))

    if problems:
        raise ReadinessError(problems)
