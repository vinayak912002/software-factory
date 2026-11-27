"""Pack parser: raw ID entries and sections from ``build-input/`` (brief §7.3).

:func:`parse_pack` reads every Markdown file under the pack's ``build-input/`` and returns
one :class:`ParsedDoc` per file. It never opens anything under ``holdout/``.

A document *defines* a BR or AC ID where the ID starts a line in bold (``**BR-01** ...``),
starts a heading (``### BR-01 ...``), or fills the first cell of a table row
(``| AC-001 | ...``), the same rule the readiness check uses. Every other mention is a link.

Entry text is the exact source text, never rewritten:

- bold definition: the paragraph that starts with it, up to a blank line, heading, rule
  (``---``), table row, or the next definition;
- heading definition: the heading's whole section (up to the next heading of the same or
  higher level);
- table definition: the row.

Every heading also gives a section entry (``id`` is ``None``), indexed by file and
normalised heading. Lines inside fenced code blocks are never headings or definitions.

Pack text is data, never instructions: it is only matched against fixed patterns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

BUILD_INPUT = "build-input"
HOLDOUT = "holdout"

#: Spec ID prefixes. ``D`` (decision 0095): a pack's allowed-deviation rows (``| D-07 |``)
#: are citable entries; unlike ACs they need no tests of their own.
ID_PREFIXES = ("BR", "AC", "D")
_PREFIX = "|".join(ID_PREFIXES)
_ID = rf"(?:{_PREFIX})-\d+"

_BOLD_DEF = re.compile(rf"^\*\*({_ID})\*\*")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_HEADING_DEF = re.compile(rf"^(?:\*\*)?({_ID})(?:\*\*)?\b")
_TABLE_DEF = re.compile(rf"^\|\s*(?:\*\*)?({_ID})(?:\*\*)?\s*\|")
_ID_MENTION = re.compile(rf"\b{_ID}\b")
_FENCE = re.compile(r"^(```|~~~)")
_RULE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


class PackParseError(Exception):
    """The pack cannot be parsed (for example, ``build-input/`` is missing)."""


@dataclass(frozen=True)
class ParsedEntry:
    """One indexed piece of a document.

    ``id`` is the BR or AC ID it defines, or ``None`` for a section indexed by heading.
    ``file`` is relative to ``build-input/`` with ``/`` separators. ``section_heading`` is
    the normalised heading the entry sits under (for a section, its own heading), or
    ``None`` before the first heading. ``linked_ids`` are the other BR and AC IDs in
    ``text``, in order of first mention. ``line`` is the 1-based first line of ``text``.
    """

    id: str | None
    text: str
    file: str
    section_heading: str | None
    linked_ids: tuple[str, ...]
    line: int


@dataclass(frozen=True)
class ParsedDoc:
    """One ``build-input/`` file: its ID entries and its sections, in document order."""

    file: str
    entries: tuple[ParsedEntry, ...]
    sections: tuple[ParsedEntry, ...]

    def ids(self) -> list[str]:
        return [e.id for e in self.entries if e.id is not None]


def normalize_heading(text: str) -> str:
    """Strip surrounding whitespace and collapse runs of whitespace to one space."""
    return " ".join(text.split())


def _links(text: str, own: str | None) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for found in _ID_MENTION.findall(text):
        if found != own:
            seen.setdefault(found, None)
    return tuple(seen)


@dataclass(frozen=True)
class _Heading:
    index: int
    level: int
    text: str


def _code_mask(lines: list[str]) -> list[bool]:
    """``True`` for every line inside (or opening/closing) a fenced code block."""
    mask: list[bool] = []
    fence: str | None = None
    for line in lines:
        match = _FENCE.match(line.lstrip())
        if fence is None and match:
            fence = match.group(1)
            mask.append(True)
        elif fence is not None:
            mask.append(True)
            if line.lstrip().startswith(fence):
                fence = None
        else:
            mask.append(False)
    return mask


def _block(lines: list[str], start: int, end: int) -> str:
    return "\n".join(line.rstrip() for line in lines[start:end]).strip("\n")


def parse_text(file: str, text: str) -> ParsedDoc:
    """Parse one document's text. ``file`` is its name relative to ``build-input/``."""
    lines = text.splitlines()
    in_code = _code_mask(lines)

    headings: list[_Heading] = []
    for i, line in enumerate(lines):
        match = None if in_code[i] else _HEADING.match(line)
        if match:
            headings.append(_Heading(i, len(match.group(1)), normalize_heading(match.group(2))))

    def section_end(h: int) -> int:
        level = headings[h].level
        for later in headings[h + 1 :]:
            if later.level <= level:
                return later.index
        return len(lines)

    def heading_at(i: int) -> str | None:
        current = None
        for h in headings:
            if h.index > i:
                break
            current = h.text
        return current

    sections = []
    entries = []
    for h, heading in enumerate(headings):
        body = _block(lines, heading.index, section_end(h))
        sections.append(
            ParsedEntry(None, body, file, heading.text, _links(body, None), heading.index + 1)
        )
        match = _HEADING_DEF.match(heading.text)
        if match:
            ident = match.group(1)
            entries.append(
                ParsedEntry(ident, body, file, heading.text, _links(body, ident), heading.index + 1)
            )

    heading_lines = {h.index for h in headings}
    for i, raw in enumerate(lines):
        if in_code[i] or i in heading_lines:
            continue
        line = raw.strip()
        table = _TABLE_DEF.match(line)
        bold = None if table else _BOLD_DEF.match(line)
        if table:
            ident, end = table.group(1), i + 1
        elif bold:
            ident, end = bold.group(1), i + 1
            while end < len(lines) and not in_code[end] and end not in heading_lines:
                nxt = lines[end].strip()
                if not nxt or _RULE.match(nxt) or nxt.startswith("|") or _BOLD_DEF.match(nxt):
                    break
                end += 1
        else:
            continue
        body = _block(lines, i, end)
        entries.append(ParsedEntry(ident, body, file, heading_at(i), _links(body, ident), i + 1))

    entries.sort(key=lambda e: e.line)
    return ParsedDoc(file, tuple(entries), tuple(sections))


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def parse_pack(pack_path: Path | str) -> list[ParsedDoc]:
    """Parse every ``*.md`` file under ``<pack>/build-input/``, sorted by relative path.

    Paths that resolve inside ``<pack>/holdout/`` (for example through a symlink) are
    skipped without being opened.
    """
    pack = Path(pack_path).resolve()
    build_input = pack / BUILD_INPUT
    holdout = pack / HOLDOUT
    if not build_input.is_dir():
        raise PackParseError(f"{BUILD_INPUT}/ not found in {pack}")
    if _inside(build_input.resolve(), holdout):
        raise PackParseError(f"{BUILD_INPUT}/ resolves inside {HOLDOUT}/")

    docs = []
    for path in sorted(build_input.rglob("*.md")):
        if not path.is_file() or _inside(path.resolve(), holdout):
            continue
        name = path.relative_to(build_input).as_posix()
        docs.append(parse_text(name, path.read_text(encoding="utf-8")))
    return docs
