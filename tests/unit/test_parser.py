"""Unit tests for factory.spec.parser (brief §7.3).

Packs are synthetic: the committed fixture ``tests/fixtures/ready-pack`` and packs built in
``tmp_path``. No real ``holdout/`` folder is ever read.
"""

from __future__ import annotations

import builtins
import io
import os
from pathlib import Path
from typing import Any

import pytest

from factory.spec import PackParseError, ParsedDoc, normalize_heading, parse_pack, parse_text

REPO_ROOT = Path(__file__).resolve().parents[2]
READY_PACK = REPO_ROOT / "tests" / "fixtures" / "ready-pack"

RULES = """# Rules

Rules run from `BR-01` to `BR-03`. This line only cites BR-02.

## Notes   and  limits

**BR-01** A note has a title
of 1 to 80 characters.
**BR-02** A body may be empty; see BR-01.

---

## Deletion

### BR-03 Deleting is final

Deleting cannot be undone (AC-002).

#### Detail

Still part of BR-03.

## After

Not BR-03 text.

```text
# not a heading
**BR-99** not a definition
| AC-999 | not a row |
```
"""

CRITERIA = """# Criteria

| AC | Description | BRs |
|---|---|---|
| AC-001 | Long title rejected. | BR-01 |
| **AC-002** | Empty body saved. | BR-02, BR-03, BR-02 |

| Test | AC |
|---|---|
| some test | AC-001 |
"""


def _doc(docs: list[ParsedDoc], file: str) -> ParsedDoc:
    return next(d for d in docs if d.file == file)


def _make_pack(root: Path) -> Path:
    pack = root / "pack"
    (pack / "build-input" / "sub").mkdir(parents=True)
    (pack / "holdout").mkdir()
    (pack / "build-input" / "02-rules.md").write_text(RULES, encoding="utf-8")
    (pack / "build-input" / "03-criteria.md").write_text(CRITERIA, encoding="utf-8")
    (pack / "build-input" / "sub" / "extra.md").write_text("# Extra\n\nText.\n", encoding="utf-8")
    (pack / "build-input" / "notes.txt").write_text("BR-77 ignored\n", encoding="utf-8")
    (pack / "holdout" / "hidden-scenarios.md").write_text("| HS-01 | SECRET |\n", "utf-8")
    return pack


# --- IDs ---------------------------------------------------------------------------


def test_br_entries_with_full_text(tmp_path: Path) -> None:
    docs = parse_pack(_make_pack(tmp_path))
    rules = _doc(docs, "02-rules.md")
    assert rules.ids() == ["BR-01", "BR-02", "BR-03"]
    br1, br2, br3 = rules.entries
    assert br1.text == "**BR-01** A note has a title\nof 1 to 80 characters."
    assert br1.section_heading == "Notes and limits"
    assert br1.line == 7
    assert br2.text == "**BR-02** A body may be empty; see BR-01."
    assert br2.linked_ids == ("BR-01",)
    assert br3.text.startswith("### BR-03 Deleting is final")
    assert "Still part of BR-03." in br3.text
    assert "Not BR-03 text." not in br3.text
    assert br3.linked_ids == ("AC-002",)


def test_ac_rows_with_linked_brs(tmp_path: Path) -> None:
    criteria = _doc(parse_pack(_make_pack(tmp_path)), "03-criteria.md")
    assert criteria.ids() == ["AC-001", "AC-002"]
    ac1, ac2 = criteria.entries
    assert ac1.text == "| AC-001 | Long title rejected. | BR-01 |"
    assert ac1.linked_ids == ("BR-01",)
    assert ac2.linked_ids == ("BR-02", "BR-03")
    assert ac2.section_heading == "Criteria"


def test_citations_and_code_blocks_are_not_definitions(tmp_path: Path) -> None:
    docs = parse_pack(_make_pack(tmp_path))
    all_ids = [i for d in docs for i in d.ids()]
    assert sorted(all_ids) == ["AC-001", "AC-002", "BR-01", "BR-02", "BR-03"]
    headings = [s.section_heading for s in _doc(docs, "02-rules.md").sections]
    assert "not a heading" not in headings


def test_fixture_pack_counts() -> None:
    docs = parse_pack(READY_PACK)
    ids = [i for d in docs for i in d.ids()]
    assert [i for i in ids if i.startswith("BR")] == ["BR-01", "BR-02", "BR-03"]
    assert [i for i in ids if i.startswith("AC")] == ["AC-001", "AC-002", "AC-003"]


# --- sections ----------------------------------------------------------------------


def test_sections_indexed_by_file_and_heading(tmp_path: Path) -> None:
    docs = parse_pack(_make_pack(tmp_path))
    rules = _doc(docs, "02-rules.md")
    by_heading = {s.section_heading: s for s in rules.sections}
    assert list(by_heading) == [
        "Rules",
        "Notes and limits",
        "Deletion",
        "BR-03 Deleting is final",
        "Detail",
        "After",
    ]
    assert all(s.id is None for s in rules.sections)
    deletion = by_heading["Deletion"]
    assert deletion.text.startswith("## Deletion")
    assert "Still part of BR-03." in deletion.text
    assert "## After" not in deletion.text
    assert deletion.linked_ids == ("BR-03", "AC-002")
    # The top-level heading's section is the whole document.
    assert by_heading["Rules"].text.endswith("```")


def test_files_without_ids_still_have_sections(tmp_path: Path) -> None:
    docs = parse_pack(_make_pack(tmp_path))
    extra = _doc(docs, "sub/extra.md")
    assert extra.entries == ()
    assert [(s.section_heading, s.text) for s in extra.sections] == [("Extra", "# Extra\n\nText.")]


def test_only_markdown_files_are_read(tmp_path: Path) -> None:
    files = [d.file for d in parse_pack(_make_pack(tmp_path))]
    assert files == ["02-rules.md", "03-criteria.md", "sub/extra.md"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("  Notes   and\tlimits ", "Notes and limits"), ("Cache", "Cache"), ("", "")],
)
def test_normalize_heading(raw: str, expected: str) -> None:
    assert normalize_heading(raw) == expected


def test_closing_hashes_and_entry_before_first_heading() -> None:
    doc = parse_text("x.md", "**BR-01** Early.\n\n##  Title   ##\n")
    assert doc.entries[0].section_heading is None
    assert doc.sections[0].section_heading == "Title"


# --- holdout guard -----------------------------------------------------------------


def test_holdout_is_never_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pack = _make_pack(tmp_path)
    holdout = (pack / "holdout").resolve()
    opened: list[Path] = []
    real_open = builtins.open
    real_io_open = io.open

    def spy(opener: Any) -> Any:
        def wrapped(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, str | os.PathLike):
                opened.append(Path(os.fspath(file)).resolve())
            return opener(file, *args, **kwargs)

        return wrapped

    monkeypatch.setattr(builtins, "open", spy(real_open))
    monkeypatch.setattr(io, "open", spy(real_io_open))
    docs = parse_pack(pack)

    assert opened, "the spy saw no file opens"
    assert not [p for p in opened if holdout in p.parents]
    assert all("SECRET" not in e.text for d in docs for e in (*d.entries, *d.sections))


def test_build_input_inside_holdout_is_refused(tmp_path: Path) -> None:
    pack = tmp_path / "pack"
    (pack / "holdout" / "build-input").mkdir(parents=True)
    try:
        (pack / "build-input").symlink_to(
            pack / "holdout" / "build-input", target_is_directory=True
        )
    except OSError as exc:  # Windows without Developer Mode cannot create symlinks
        pytest.skip(f"cannot create a symlink here: {exc}")
    with pytest.raises(PackParseError, match="resolves inside holdout"):
        parse_pack(pack)


def test_missing_build_input_raises(tmp_path: Path) -> None:
    with pytest.raises(PackParseError, match="build-input/ not found"):
        parse_pack(tmp_path)
