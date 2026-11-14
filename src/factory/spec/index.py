"""Spec index: O(1) lookup of pack entries by ID and by file + heading (brief §7.3).

:class:`SpecIndex` is built from the :class:`~factory.spec.parser.ParsedDoc` objects that
:func:`~factory.spec.parser.parse_pack` returns. Building it checks the pack's IDs:

- every BR or AC ID is defined exactly once across ``build-input/``;
- every ID an entry or section links to is defined somewhere.

If either check fails, :class:`SpecIndexError` lists every problem. Lookups never rewrite
text: they return the parser's entries as they are.

Headings may repeat within one file. They are all indexed; :meth:`SpecIndex.get_section`
refuses an ambiguous heading instead of guessing which section is meant.

``holdout/`` is never indexed: :func:`build_spec_index` reads the pack only through
:func:`~factory.spec.parser.parse_pack`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from factory.spec.parser import (
    ID_PREFIXES,
    ParsedDoc,
    ParsedEntry,
    normalize_heading,
    parse_pack,
)

_ID_ORDER = re.compile(r"^([A-Z]+)-(\d+)$")


class SpecLookupError(KeyError):
    """A lookup found nothing (or more than one section). ``key`` is what was asked for."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message

    def __str__(self) -> str:
        return self.message


class SpecIndexError(Exception):
    """The pack's IDs do not resolve. ``problems`` lists every problem found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("Spec index has unresolved IDs:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = problems


@dataclass(frozen=True)
class SearchHit:
    """Where a match is: never its text. ``id`` is ``None`` for a section."""

    id: str | None
    file: str
    section_heading: str | None
    line: int


def _id_sort_key(ident: str) -> tuple[int, int, str]:
    match = _ID_ORDER.match(ident)
    if match is None or match.group(1) not in ID_PREFIXES:
        return (len(ID_PREFIXES), 0, ident)
    return (ID_PREFIXES.index(match.group(1)), int(match.group(2)), ident)


class SpecIndex:
    """Index of a pack's ID entries and sections. Build with :meth:`from_docs`."""

    def __init__(
        self,
        by_id: dict[str, ParsedEntry],
        sections: dict[tuple[str, str], tuple[ParsedEntry, ...]],
        entries: tuple[ParsedEntry, ...],
    ) -> None:
        self._by_id = by_id
        self._sections = sections
        self._entries = entries

    @classmethod
    def from_docs(cls, docs: Iterable[ParsedDoc]) -> SpecIndex:
        """Assemble the index. Raises :class:`SpecIndexError` if any ID does not resolve."""
        docs = sorted(docs, key=lambda d: d.file)
        defined: dict[str, list[ParsedEntry]] = {}
        sections: dict[tuple[str, str], list[ParsedEntry]] = {}
        everything: list[ParsedEntry] = []
        for doc in docs:
            for entry in doc.entries:
                if entry.id is not None:
                    defined.setdefault(entry.id, []).append(entry)
            for section in doc.sections:
                if section.section_heading is not None:
                    key = (doc.file, section.section_heading)
                    sections.setdefault(key, []).append(section)
            everything.extend(doc.entries)
            everything.extend(doc.sections)

        problems: list[str] = []
        for ident in sorted(defined, key=_id_sort_key):
            places = defined[ident]
            if len(places) > 1:
                where = ", ".join(f"{e.file}:{e.line}" for e in places)
                problems.append(f"{ident} is defined more than once ({where})")
        for entry in everything:
            for link in entry.linked_ids:
                if link not in defined:
                    label = entry.id or f"section {entry.section_heading!r}"
                    problems.append(
                        f"{link} is cited by {label} ({entry.file}:{entry.line}) but is not defined"
                    )
        if problems:
            raise SpecIndexError(problems)

        everything.sort(key=lambda e: (e.file, e.line, e.id is None))
        return cls(
            {ident: places[0] for ident, places in defined.items()},
            {key: tuple(found) for key, found in sections.items()},
            tuple(everything),
        )

    def get_by_id(self, ident: str) -> ParsedEntry:
        """The entry that defines ``ident``: exact text, file, heading, and linked IDs."""
        try:
            return self._by_id[ident]
        except KeyError:
            raise SpecLookupError(ident, f"Unknown spec ID: {ident}") from None

    def get_section(self, file: str, heading: str) -> str:
        """Exact text of the section under ``heading`` in ``file`` (relative to build-input/).

        The heading is normalised the same way the parser normalises it. Raises
        :class:`SpecLookupError` if there is no such section, or more than one.
        """
        wanted = normalize_heading(heading)
        key = f"{file}#{wanted}"
        found = self._sections.get((file, wanted))
        if not found:
            raise SpecLookupError(key, f"Unknown section: {wanted!r} in {file}")
        if len(found) > 1:
            lines = ", ".join(str(s.line) for s in found)
            raise SpecLookupError(
                key, f"Ambiguous section: {wanted!r} appears in {file} at lines {lines}"
            )
        return found[0].text

    def sections_in(self, file: str) -> tuple[ParsedEntry, ...]:
        """Every section of ``file``, in line order. Empty if the file is not indexed.

        A section's text includes its subsections, as in :meth:`get_section`.
        """
        found = [s for (f, _), group in self._sections.items() if f == file for s in group]
        return tuple(sorted(found, key=lambda s: s.line))

    def search(self, query: str) -> list[SearchHit]:
        """Locations of entries and sections whose text contains every word of ``query``.

        Matching ignores case. Results hold IDs and locations only, never text, so the
        caller must fetch exact text with :meth:`get_by_id` or :meth:`get_section`.
        """
        words = query.casefold().split()
        if not words:
            return []
        hits = []
        for entry in self._entries:
            haystack = entry.text.casefold()
            if all(word in haystack for word in words):
                hits.append(SearchHit(entry.id, entry.file, entry.section_heading, entry.line))
        return hits

    def all_ids(self) -> list[str]:
        """Every defined ID: BRs then ACs, each by number (``BR-01``, ``BR-02``, ``AC-001``)."""
        return sorted(self._by_id, key=_id_sort_key)


def build_spec_index(pack_path: Path | str) -> SpecIndex:
    """Parse ``<pack>/build-input/`` and build its index. Never reads ``holdout/``."""
    return SpecIndex.from_docs(parse_pack(pack_path))
