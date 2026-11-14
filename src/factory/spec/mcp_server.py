"""Spec MCP server: serves the spec index to agents (brief §7.3).

This module serves five tools. The first four read from a
:class:`~factory.spec.index.SpecIndex`:

- ``get_rule(id)``: a business rule (``BR-xx``), with its exact text and links;
- ``get_criteria(id)``: an acceptance criterion (``AC-xxx``), with its exact text and links;
- ``get_section(file, heading)``: the exact text of one section;
- ``search_spec(query)``: IDs and locations only, never text, so the agent must then
  fetch the exact text with one of the tools above;
- ``raise_question(code, ids, question, options)``: records a blocking question as an
  open ``escalations`` row and returns a stop signal (decision 0028).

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
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from factory.escalation.questions import (
    QUESTION_STOP_CODES,
    QuestionContext,
    QuestionError,
    QuestionRecorder,
    database_recorder,
    validate_question,
)
from factory.spec.index import SpecIndex, SpecLookupError, build_spec_index
from factory.spec.parser import ParsedEntry, normalize_heading

SERVER_NAME = "spec"

RULE_PREFIX = "BR-"
CRITERIA_PREFIX = "AC-"

#: Key of the stop signal in a ``raise_question`` result (decision 0028).
STOP_KEY = "stop"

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
GET_SECTION_DESCRIPTION = (
    "Get the exact text of one section of the spec. `file` is the file name under "
    "build-input/ (for example 02-business-rules.md) and `heading` is the section heading "
    'without the leading #s. Returns {"error": ...} if there is no such section, or if '
    "the heading appears more than once in the file."
)
SEARCH_SPEC_DESCRIPTION = (
    "Find where the spec mentions something. Returns the ID (null for a section without "
    "an ID), file and heading of every entry or section whose text contains every word of "
    "`query`, ignoring case. It never returns text: fetch the exact text with get_rule, "
    "get_criteria or get_section before relying on it."
)
RAISE_QUESTION_DESCRIPTION = (
    "Ask the owner a blocking question instead of guessing, then stop work. `code` is one "
    "of "
    + ", ".join(c.value for c in QUESTION_STOP_CODES)
    + " (STUCK-MISSING-INFO when the spec lacks a detail you need; STUCK-CONFLICT when "
    "two documents, or a test and the spec, disagree, citing both IDs). `ids` are the spec "
    "IDs the question is about, `question` is the question, and `options` are the answers "
    'you can see. Returns {"stop": true, ...}: end the session when you get it. Returns '
    '{"error": ...} if an argument is invalid; fix it and call again.'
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


def _is_known(index: SpecIndex, ident: str) -> bool:
    try:
        index.get_by_id(ident)
    except SpecLookupError:
        return False
    return True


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


def section(index: SpecIndex, file: str, heading: str) -> dict[str, Any]:
    """The ``get_section`` result: exact text, or ``{"error": ...}``. Never raises.

    The heading is normalised the way the parser normalises headings (surrounding
    whitespace stripped, inner runs collapsed), so ``"  Cache   rules "`` finds the
    section ``Cache rules``.
    """
    file = file.strip()
    try:
        text = index.get_section(file, heading)
    except SpecLookupError as exc:
        return {"error": str(exc)}
    return {"file": file, "heading": normalize_heading(heading), "text": text}


def search(index: SpecIndex, query: str) -> dict[str, Any]:
    """The ``search_spec`` result: one ``{id, file, heading}`` per match and no text."""
    matches = [
        {"id": hit.id, "file": hit.file, "heading": hit.section_heading}
        for hit in index.search(query)
    ]
    return {"query": query, "matches": matches}


def raise_question(
    index: SpecIndex,
    recorder: QuestionRecorder | None,
    code: str,
    ids: Sequence[str],
    question: str,
    options: Sequence[str],
) -> dict[str, Any]:
    """The ``raise_question`` result: a stop signal once recorded, else ``{"error": ...}``.

    Every cited ID must exist in the index, so the owner's issue never points at a
    requirement that is not in the pack. Nothing is recorded when any check fails.
    """
    if recorder is None:
        return {
            "error": "raise_question is not connected to a run on this server; stop and put "
            "the question in your final message"
        }
    try:
        checked = validate_question(code, ids, question, options)
    except QuestionError as exc:
        return {"error": str(exc)}
    unknown = [ident for ident in checked.ids if not _is_known(index, ident)]
    if unknown:
        return {"error": f"ID not found: {', '.join(unknown)}"}
    raised = recorder(checked)
    return {
        STOP_KEY: True,
        "escalation_id": str(raised.escalation_id),
        "stop_code": checked.code.value,
        "message": (
            f"Question recorded as {checked.code.value}. Stop work on this task now and end "
            "the session. The task resumes after the owner answers."
        ),
    }


def create_spec_server(index: SpecIndex, recorder: QuestionRecorder | None = None) -> MCPServer:
    """Build the MCP server for ``index``.

    ``recorder`` stores what ``raise_question`` receives (normally
    :func:`~factory.escalation.questions.database_recorder` for one run and task). Without
    one, ``raise_question`` is still listed but answers with an error.
    """
    server: MCPServer = MCPServer(
        name=SERVER_NAME,
        instructions=(
            "Exact text of the pack's business rules, acceptance criteria and sections. "
            "Quote spec text from these tools, never from memory or from search results. "
            "Call raise_question instead of guessing."
        ),
    )

    def get_rule(id: str) -> dict[str, Any]:
        return lookup(index, id, RULE_PREFIX)

    def get_criteria(id: str) -> dict[str, Any]:
        return lookup(index, id, CRITERIA_PREFIX)

    def get_section(file: str, heading: str) -> dict[str, Any]:
        return section(index, file, heading)

    def search_spec(query: str) -> dict[str, Any]:
        return search(index, query)

    def raise_question_tool(
        code: str, ids: list[str], question: str, options: list[str]
    ) -> dict[str, Any]:
        return raise_question(index, recorder, code, ids, question, options)

    server.add_tool(get_rule, name="get_rule", description=GET_RULE_DESCRIPTION)
    server.add_tool(get_criteria, name="get_criteria", description=GET_CRITERIA_DESCRIPTION)
    server.add_tool(get_section, name="get_section", description=GET_SECTION_DESCRIPTION)
    server.add_tool(search_spec, name="search_spec", description=SEARCH_SPEC_DESCRIPTION)
    server.add_tool(
        raise_question_tool, name="raise_question", description=RAISE_QUESTION_DESCRIPTION
    )
    return server


def spec_mcp_config(
    pack_path: Path | str,
    *,
    python: str = sys.executable,
    context: QuestionContext | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """The ``mcp_config`` that makes an OpenHands agent launch this server over stdio.

    Pass it as ``OpenHandsAgentRunner(mcp_config=...)``. ``python`` is the interpreter in
    the place the agent runs (inside the builder container, its own Python), and
    ``pack_path`` is the pack as that place sees it (``/pack`` in the container).

    ``context`` connects ``raise_question`` to a run, story and task. The server then
    needs ``DATABASE_URL``. A stdio server inherits only a few safe variables, so pass
    it in ``env`` (decision 0028).
    """
    args = ["-m", "factory.spec.mcp_server", "--pack", str(pack_path)]
    if context is not None:
        args += ["--run-id", str(context.run_id)]
        if context.story_id is not None:
            args += ["--story-id", str(context.story_id)]
        if context.task_id is not None:
            args += ["--task-id", str(context.task_id)]
    entry: dict[str, Any] = {"command": python, "args": args}
    if env:
        entry["env"] = dict(env)
    return {SERVER_NAME: entry}


def main(argv: Sequence[str] | None = None) -> None:
    """Build the index for ``--pack`` and serve it over stdio until the client closes.

    With ``--run-id`` (and optionally ``--story-id`` and ``--task-id``), ``raise_question``
    writes to the database at ``DATABASE_URL``.
    """
    parser = argparse.ArgumentParser(prog="python -m factory.spec.mcp_server")
    parser.add_argument("--pack", required=True, help="Pack directory (holds build-input/)")
    parser.add_argument("--run-id", type=uuid.UUID, help="Run that raised questions belong to")
    parser.add_argument("--story-id", type=uuid.UUID, help="Story of the task, if any")
    parser.add_argument("--task-id", type=uuid.UUID, help="Task the session works on, if any")
    args = parser.parse_args(argv)
    if args.run_id is None and (args.story_id is not None or args.task_id is not None):
        parser.error("--story-id and --task-id need --run-id")
    recorder: QuestionRecorder | None = None
    if args.run_id is not None:
        from factory.db.session import get_session_factory

        context = QuestionContext(args.run_id, args.story_id, args.task_id)
        recorder = database_recorder(get_session_factory(), context)
    create_spec_server(build_spec_index(args.pack), recorder).run("stdio")


if __name__ == "__main__":
    main()
