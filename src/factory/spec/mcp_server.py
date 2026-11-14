"""Spec MCP server: serves the spec index to agents (brief §7.3).

This module serves two tools, both reading from a :class:`~factory.spec.index.SpecIndex`:

- ``get_rule(id)``: a business rule (``BR-xx``), with its exact text and links;
- ``get_criteria(id)``: an acceptance criterion (``AC-xxx``), with its exact text and links.

``get_section``, ``search_spec`` and ``raise_question`` come in E1-S3-T2.

A lookup that finds nothing returns ``{"error": "ID not found: BR-99"}`` instead of
raising, so the agent sees a plain answer it can act on (decision 0027). Text is
returned exactly as the index holds it, never rewritten.

Run it over stdio with ``python -m factory.spec.mcp_server --pack <pack-dir>``. The
OpenHands SDK launches it from the config :func:`spec_mcp_config` returns. The MCP SDK
API used here was confirmed against the installed ``mcp`` 2.3.0 (decision 0027).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from factory.spec.index import SpecIndex, SpecLookupError, build_spec_index
from factory.spec.parser import ParsedEntry

SERVER_NAME = "spec"

RULE_PREFIX = "BR-"
CRITERIA_PREFIX = "AC-"

GET_RULE_DESCRIPTION = (
    "Get one business rule by its ID (for example BR-01). Returns the rule's exact text "
    "from the pack, the file and section heading it is in, and the IDs it links to. "
    'Returns {"error": ...} if no such rule exists.'
)
GET_CRITERIA_DESCRIPTION = (
    "Get one acceptance criterion by its ID (for example AC-001). Returns the criterion's "
    "exact text from the pack, the file and section heading it is in, and the IDs it "
    'links to. Returns {"error": ...} if no such criterion exists.'
)


def _entry_result(entry: ParsedEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "text": entry.text,
        "file": entry.file,
        "section_heading": entry.section_heading,
        "linked_ids": list(entry.linked_ids),
    }


def _not_found(ident: str) -> dict[str, Any]:
    return {"error": f"ID not found: {ident}"}


def lookup(index: SpecIndex, ident: str, prefix: str) -> dict[str, Any]:
    """Look up ``ident`` and return the tool result. Never raises for a bad ID.

    ``prefix`` is the ID kind the tool serves (``BR-`` or ``AC-``). An ID of the other
    kind gets an error that names the right tool, so an agent that called the wrong
    one can recover.
    """
    ident = ident.strip()
    if prefix == RULE_PREFIX and ident.startswith(CRITERIA_PREFIX):
        return {"error": f"{ident} is an acceptance criterion, not a rule; use get_criteria"}
    if prefix == CRITERIA_PREFIX and ident.startswith(RULE_PREFIX):
        return {"error": f"{ident} is a business rule, not a criterion; use get_rule"}
    if not ident.startswith(prefix):
        return _not_found(ident)
    try:
        entry = index.get_by_id(ident)
    except SpecLookupError:
        return _not_found(ident)
    return _entry_result(entry)


def create_spec_server(index: SpecIndex) -> MCPServer:
    """Build the MCP server for ``index``. It holds no other state."""
    server: MCPServer = MCPServer(
        name=SERVER_NAME,
        instructions=(
            "Exact text of the pack's business rules and acceptance criteria. Quote rule "
            "and criteria text from these tools, never from memory."
        ),
    )

    def get_rule(id: str) -> dict[str, Any]:
        return lookup(index, id, RULE_PREFIX)

    def get_criteria(id: str) -> dict[str, Any]:
        return lookup(index, id, CRITERIA_PREFIX)

    server.add_tool(get_rule, name="get_rule", description=GET_RULE_DESCRIPTION)
    server.add_tool(get_criteria, name="get_criteria", description=GET_CRITERIA_DESCRIPTION)
    return server


def spec_mcp_config(
    pack_path: Path | str, *, python: str = sys.executable
) -> dict[str, dict[str, Any]]:
    """The ``mcp_config`` that makes an OpenHands agent launch this server over stdio.

    Pass it as ``OpenHandsAgentRunner(mcp_config=...)``. ``python`` is the interpreter in
    the place the agent runs (inside the builder container, its own Python), and
    ``pack_path`` is the pack as that place sees it (``/pack`` in the container).
    """
    return {
        SERVER_NAME: {
            "command": python,
            "args": ["-m", "factory.spec.mcp_server", "--pack", str(pack_path)],
        }
    }


def main(argv: Sequence[str] | None = None) -> None:
    """Build the index for ``--pack`` and serve it over stdio until the client closes."""
    parser = argparse.ArgumentParser(prog="python -m factory.spec.mcp_server")
    parser.add_argument("--pack", required=True, help="Pack directory (holds build-input/)")
    args = parser.parse_args(argv)
    create_spec_server(build_spec_index(args.pack)).run("stdio")


if __name__ == "__main__":
    main()
