"""Pack parser, spec index, MCP server, context bundles."""

from factory.spec.index import (
    SearchHit,
    SpecIndex,
    SpecIndexError,
    SpecLookupError,
    build_spec_index,
)
from factory.spec.parser import (
    PackParseError,
    ParsedDoc,
    ParsedEntry,
    normalize_heading,
    parse_pack,
    parse_text,
)

__all__ = [
    "PackParseError",
    "ParsedDoc",
    "ParsedEntry",
    "SearchHit",
    "SpecIndex",
    "SpecIndexError",
    "SpecLookupError",
    "build_spec_index",
    "normalize_heading",
    "parse_pack",
    "parse_text",
]
