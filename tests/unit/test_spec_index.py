"""Unit tests for factory.spec.index (brief §7.3).

Packs are synthetic: documents parsed from strings with ``parse_text`` and the committed
fixture ``tests/fixtures/ready-pack``. No real ``holdout/`` folder is ever read.
"""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import pytest

from factory.spec import (
    SearchHit,
    SpecIndex,
    SpecIndexError,
    SpecLookupError,
    build_spec_index,
    parse_pack,
    parse_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
READY_PACK = REPO_ROOT / "tests" / "fixtures" / "ready-pack"

RULES = """# 02 Business Rules

## Balance

**BR-01** The balance never goes below zero.
**BR-02** A withdrawal larger than the balance is refused; see BR-01.

### Detail

Balance detail text.

## Fees

| ID | Rule |
|---|---|
| BR-10 | A fee is charged per transfer. |
"""

CRITERIA = """# 03 Acceptance Criteria

### AC-001 Refuse overdraft

Given a balance of 5, withdrawing 10 is refused (BR-01, BR-02).

### AC-002 Charge a fee

A transfer charges one fee (BR-10).
"""


def _index(*docs: tuple[str, str]) -> SpecIndex:
    return SpecIndex.from_docs(parse_text(name, text) for name, text in docs)


@pytest.fixture
def index() -> SpecIndex:
    return _index(("02-business-rules.md", RULES), ("03-acceptance-criteria.md", CRITERIA))


def test_get_by_id_returns_exact_text_and_links(index: SpecIndex) -> None:
    entry = index.get_by_id("BR-02")
    assert entry.text == "**BR-02** A withdrawal larger than the balance is refused; see BR-01."
    assert entry.file == "02-business-rules.md"
    assert entry.section_heading == "Balance"
    assert entry.linked_ids == ("BR-01",)

    assert index.get_by_id("BR-01").text == "**BR-01** The balance never goes below zero."
    assert index.get_by_id("BR-10").text == "| BR-10 | A fee is charged per transfer. |"
    criteria = index.get_by_id("AC-001")
    assert criteria.text.startswith("### AC-001 Refuse overdraft\n")
    assert criteria.linked_ids == ("BR-01", "BR-02")


def test_unknown_id_raises_lookup_error_naming_it(index: SpecIndex) -> None:
    with pytest.raises(SpecLookupError) as caught:
        index.get_by_id("NONEXISTENT")
    assert caught.value.key == "NONEXISTENT"
    assert "NONEXISTENT" in str(caught.value)
    assert isinstance(caught.value, KeyError)


def test_get_section_returns_exact_section_text(index: SpecIndex) -> None:
    text = index.get_section("02-business-rules.md", "Balance")
    assert text == (
        "## Balance\n\n"
        "**BR-01** The balance never goes below zero.\n"
        "**BR-02** A withdrawal larger than the balance is refused; see BR-01.\n\n"
        "### Detail\n\n"
        "Balance detail text."
    )
    assert index.get_section("02-business-rules.md", "  Detail ") == (
        "### Detail\n\nBalance detail text."
    )


def test_get_section_unknown_file_or_heading(index: SpecIndex) -> None:
    with pytest.raises(SpecLookupError, match="Unknown section"):
        index.get_section("02-business-rules.md", "Nope")
    with pytest.raises(SpecLookupError, match="Unknown section"):
        index.get_section("03-acceptance-criteria.md", "Balance")


def test_get_section_ambiguous_heading_is_refused() -> None:
    index = _index(("notes.md", "# Top\n\n## Notes\n\nfirst\n\n## Notes\n\nsecond\n"))
    with pytest.raises(SpecLookupError, match=r"Ambiguous section.*lines 3, 7"):
        index.get_section("notes.md", "Notes")
    assert index.get_section("notes.md", "Top").startswith("# Top")


def test_search_returns_locations_only(index: SpecIndex) -> None:
    hits = index.search("REFUSED")
    assert all(isinstance(hit, SearchHit) for hit in hits)
    assert {f.name for f in fields(SearchHit)} == {"id", "file", "section_heading", "line"}
    assert [hit.id for hit in hits if hit.id] == ["BR-02", "AC-001"]
    assert SearchHit(None, "02-business-rules.md", "Balance", 3) in hits
    for hit in hits:
        assert "refused" not in repr(hit).casefold()


def test_search_needs_every_word_and_empty_query_matches_nothing(index: SpecIndex) -> None:
    assert [h.id for h in index.search("fee transfer") if h.id] == ["BR-10", "AC-002"]
    assert index.search("zero overdraft") == []
    assert index.search("   ") == []


def test_all_ids_sorted_brs_then_acs(index: SpecIndex) -> None:
    assert index.all_ids() == ["BR-01", "BR-02", "BR-10", "AC-001", "AC-002"]


def test_dangling_link_raises_at_build_time() -> None:
    criteria = CRITERIA + "\n### AC-003 Orphan\n\nCites BR-99 and BR-98.\n"
    with pytest.raises(SpecIndexError) as caught:
        _index(("02-business-rules.md", RULES), ("03-acceptance-criteria.md", criteria))
    problems = caught.value.problems
    assert any(p.startswith("BR-99 is cited by AC-003") for p in problems)
    assert any(p.startswith("BR-98 is cited by AC-003") for p in problems)
    assert "BR-99" in str(caught.value)


def test_dangling_link_in_plain_section_raises() -> None:
    with pytest.raises(SpecIndexError, match="BR-07 is cited by section 'Intro'"):
        _index(("01-intro.md", "## Intro\n\nSee BR-07.\n"))


def test_duplicate_definition_raises_at_build_time() -> None:
    other = "## Copy\n\n**BR-01** A second definition.\n"
    with pytest.raises(SpecIndexError) as caught:
        _index(("02-business-rules.md", RULES), ("99-extra.md", other))
    assert caught.value.problems == [
        "BR-01 is defined more than once (02-business-rules.md:5, 99-extra.md:3)"
    ]


def test_build_spec_index_from_fixture_pack() -> None:
    index = build_spec_index(READY_PACK)
    defined = sorted(i for doc in parse_pack(READY_PACK) for i in doc.ids())
    assert sorted(index.all_ids()) == defined
    for ident in defined:
        assert index.get_by_id(ident).id == ident
