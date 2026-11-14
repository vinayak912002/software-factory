"""Unit tests for factory.spec.mcp_server (brief §7.3, decision 0027).

The pack is synthetic, written to ``tmp_path`` with the real pack's file names
(``02-business-rules.md``, ``03-acceptance-criteria.md``). Tools are called through the
MCP SDK's in-process ``Client``, so each call goes through the same tool-call handling a
real client gets. One test launches the server over stdio, the way OpenHands does.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp_types import CallToolResult, TextContent
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session

from factory.db import metadata
from factory.db.models import (
    Escalation,
    EscalationKind,
    EscalationStatus,
    Risk,
    Run,
    StopCode,
    Story,
    Task,
)
from factory.db.session import get_session_factory
from factory.escalation.questions import (
    QUESTION_STOP_CODES,
    QuestionContext,
    QuestionError,
    database_recorder,
    validate_question,
)
from factory.spec import build_spec_index
from factory.spec.mcp_server import STOP_KEY, create_spec_server, main, spec_mcp_config

RULES = """# 02 Business Rules

Rules are numbered `BR-01` onwards.

## Cache

**BR-01** Pages are cached for 7 days.
A stale page is refreshed on the next lookup.

**BR-02** The cache lives under the user's cache directory.

## Network

**BR-03** A failed download leaves the cache unchanged. See BR-01.

## Balance

**BR-04** The cache balance is shown in whole days.
"""

CRITERIA = """# 03 Acceptance Criteria

| ID | Criterion | Rules |
|---|---|---|
| AC-001 | A page cached 8 days ago is downloaded again. | BR-01 |
| AC-002 | A failed download keeps the old page. | BR-03, BR-01 |
"""

DESIGN = """# 04 Design

## Account   balance

The account balance screen follows BR-04.

## Examples

First example.

## Examples

Second example.
"""

BR_01_TEXT = "**BR-01** Pages are cached for 7 days.\nA stale page is refreshed on the next lookup."


def _run[T](make: Callable[[], Coroutine[Any, Any, T]]) -> T:
    return asyncio.run(make())


@pytest.fixture
def pack(tmp_path: Path) -> Path:
    build_input = tmp_path / "pack" / "build-input"
    build_input.mkdir(parents=True)
    (build_input / "02-business-rules.md").write_text(RULES, encoding="utf-8")
    (build_input / "03-acceptance-criteria.md").write_text(CRITERIA, encoding="utf-8")
    (build_input / "04-design.md").write_text(DESIGN, encoding="utf-8")
    return tmp_path / "pack"


def _call(pack: Path, tool: str, args: dict[str, Any]) -> CallToolResult:
    server = create_spec_server(build_spec_index(pack))

    async def go() -> CallToolResult:
        async with Client(server) as client:
            return await client.call_tool(tool, args)

    return _run(go)


def _text(result: CallToolResult) -> str:
    assert len(result.content) == 1
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


def test_lists_the_five_tools_with_their_required_arguments(pack: Path) -> None:
    server = create_spec_server(build_spec_index(pack))

    async def go() -> list[Any]:
        async with Client(server) as client:
            return list((await client.list_tools()).tools)

    tools = {t.name: t for t in _run(go)}
    assert set(tools) == {
        "get_rule",
        "get_criteria",
        "get_section",
        "search_spec",
        "raise_question",
    }
    required = {
        "get_rule": ["id"],
        "get_criteria": ["id"],
        "get_section": ["file", "heading"],
        "search_spec": ["query"],
        "raise_question": ["code", "ids", "question", "options"],
    }
    for name, tool in tools.items():
        assert tool.input_schema["required"] == required[name]
        assert tool.description
    for name in ("get_rule", "get_criteria"):
        assert tools[name].input_schema["properties"]["id"]["type"] == "string"
    question_props = tools["raise_question"].input_schema["properties"]
    assert question_props["ids"]["type"] == "array"
    assert question_props["options"]["type"] == "array"
    assert question_props["ids"]["items"]["type"] == "string"


def test_get_rule_returns_exact_text_from_the_rules_file(pack: Path) -> None:
    result = _call(pack, "get_rule", {"id": "BR-01"})

    assert result.is_error is False
    assert result.structured_content == {
        "id": "BR-01",
        "text": BR_01_TEXT,
        "file": "02-business-rules.md",
        "section_heading": "Cache",
        "linked_ids": [],
    }
    source = (pack / "build-input" / "02-business-rules.md").read_text(encoding="utf-8")
    assert BR_01_TEXT in source


def test_get_rule_returns_links(pack: Path) -> None:
    result = _call(pack, "get_rule", {"id": "BR-03"})

    assert result.structured_content is not None
    assert result.structured_content["text"] == (
        "**BR-03** A failed download leaves the cache unchanged. See BR-01."
    )
    assert result.structured_content["linked_ids"] == ["BR-01"]
    assert result.structured_content["section_heading"] == "Network"


def test_get_criteria_returns_exact_row_and_links(pack: Path) -> None:
    result = _call(pack, "get_criteria", {"id": "AC-002"})

    assert result.is_error is False
    assert result.structured_content == {
        "id": "AC-002",
        "text": "| AC-002 | A failed download keeps the old page. | BR-03, BR-01 |",
        "file": "03-acceptance-criteria.md",
        "section_heading": "03 Acceptance Criteria",
        "linked_ids": ["BR-03", "BR-01"],
    }


def test_unknown_rule_returns_error_dict_without_raising(pack: Path) -> None:
    result = _call(pack, "get_rule", {"id": "BR-99"})

    assert result.is_error is False
    assert result.structured_content == {"error": "ID not found: BR-99"}


def test_unknown_criteria_returns_error_dict(pack: Path) -> None:
    result = _call(pack, "get_criteria", {"id": "AC-999"})

    assert result.structured_content == {"error": "ID not found: AC-999"}


@pytest.mark.parametrize("ident", ["", "hello", "br-01", "XX-01"])
def test_non_ids_return_not_found(pack: Path, ident: str) -> None:
    result = _call(pack, "get_rule", {"id": ident})

    assert result.structured_content == {"error": f"ID not found: {ident}"}


def test_wrong_kind_of_id_names_the_right_tool(pack: Path) -> None:
    as_rule = _call(pack, "get_rule", {"id": "AC-001"})
    as_criteria = _call(pack, "get_criteria", {"id": "BR-01"})

    assert as_rule.structured_content == {
        "error": "AC-001 is an acceptance criterion, not a rule; use get_criteria"
    }
    assert as_criteria.structured_content == {
        "error": "BR-01 is a business rule, not a criterion; use get_rule"
    }


def test_surrounding_whitespace_is_ignored(pack: Path) -> None:
    result = _call(pack, "get_rule", {"id": "  BR-01 "})

    assert result.structured_content is not None
    assert result.structured_content["text"] == BR_01_TEXT


def test_text_block_is_the_json_of_the_result(pack: Path) -> None:
    # OpenHands agents see only the text blocks, not structured_content (decision 0027).
    found = _call(pack, "get_rule", {"id": "BR-01"})
    missing = _call(pack, "get_rule", {"id": "BR-99"})

    assert json.loads(_text(found)) == found.structured_content
    assert json.loads(_text(missing)) == {"error": "ID not found: BR-99"}


def test_missing_argument_is_a_tool_error_not_a_crash(pack: Path) -> None:
    result = _call(pack, "get_rule", {})

    assert result.is_error is True


def test_spec_mcp_config_is_a_valid_openhands_stdio_server(pack: Path) -> None:
    from openhands.sdk.mcp import MCPServer as OpenHandsMCPServer

    config = spec_mcp_config(pack, python="/usr/local/bin/python")

    assert config == {
        "spec": {
            "command": "/usr/local/bin/python",
            "args": ["-m", "factory.spec.mcp_server", "--pack", str(pack)],
        }
    }
    server = OpenHandsMCPServer(**config["spec"])
    assert server.command == "/usr/local/bin/python"


def test_serves_over_stdio_from_the_config(pack: Path) -> None:
    entry = spec_mcp_config(pack, python=sys.executable)["spec"]
    params = StdioServerParameters(command=entry["command"], args=entry["args"])

    async def go() -> tuple[CallToolResult, CallToolResult]:
        async with Client(params) as client:
            found = await client.call_tool("get_rule", {"id": "BR-01"})
            missing = await client.call_tool("get_rule", {"id": "BR-99"})
            return found, missing

    found, missing = _run(go)
    assert found.structured_content is not None
    assert found.structured_content["text"] == BR_01_TEXT
    assert missing.structured_content == {"error": "ID not found: BR-99"}


# --------------------------------------------------------------------------- get_section


def test_get_section_returns_exact_section_text(pack: Path) -> None:
    result = _call(pack, "get_section", {"file": "04-design.md", "heading": "Account balance"})

    assert result.is_error is False
    assert result.structured_content == {
        "file": "04-design.md",
        "heading": "Account balance",
        "text": "## Account   balance\n\nThe account balance screen follows BR-04.",
    }
    source = (pack / "build-input" / "04-design.md").read_text(encoding="utf-8")
    assert result.structured_content["text"] in source


def test_get_section_normalises_the_heading(pack: Path) -> None:
    exact = _call(pack, "get_section", {"file": "04-design.md", "heading": "Account balance"})
    messy = _call(
        pack, "get_section", {"file": " 04-design.md ", "heading": "  Account \t  balance  "}
    )

    assert messy.structured_content == exact.structured_content


def test_get_section_unknown_heading_or_file_returns_error(pack: Path) -> None:
    heading = _call(pack, "get_section", {"file": "04-design.md", "heading": "Nope"})
    file = _call(pack, "get_section", {"file": "99-missing.md", "heading": "Balance"})

    assert heading.is_error is False
    assert heading.structured_content == {"error": "Unknown section: 'Nope' in 04-design.md"}
    assert file.structured_content == {"error": "Unknown section: 'Balance' in 99-missing.md"}


def test_get_section_ambiguous_heading_returns_error(pack: Path) -> None:
    result = _call(pack, "get_section", {"file": "04-design.md", "heading": "Examples"})

    assert result.structured_content == {
        "error": "Ambiguous section: 'Examples' appears in 04-design.md at lines 7, 11"
    }


# --------------------------------------------------------------------------- search_spec


def test_search_spec_returns_ids_and_locations_only(pack: Path) -> None:
    result = _call(pack, "search_spec", {"query": "balance"})

    assert result.is_error is False
    assert result.structured_content == {
        "query": "balance",
        "matches": [
            {"id": None, "file": "02-business-rules.md", "heading": "02 Business Rules"},
            {"id": None, "file": "02-business-rules.md", "heading": "Balance"},
            {"id": "BR-04", "file": "02-business-rules.md", "heading": "Balance"},
            {"id": None, "file": "04-design.md", "heading": "04 Design"},
            {"id": None, "file": "04-design.md", "heading": "Account balance"},
        ],
    }
    for match in result.structured_content["matches"]:
        assert set(match) == {"id", "file", "heading"}
    # No spec text leaks through, in the structured result or the text block the agent reads.
    text = _text(result)
    assert "whole days" not in text
    assert "screen follows" not in text
    assert json.loads(text) == result.structured_content


def test_search_spec_ignores_case_and_needs_every_word(pack: Path) -> None:
    both = _call(pack, "search_spec", {"query": "BALANCE Whole"})
    none = _call(pack, "search_spec", {"query": "balance zebra"})
    empty = _call(pack, "search_spec", {"query": "   "})

    assert both.structured_content is not None
    ids = [m["id"] for m in both.structured_content["matches"] if m["id"] is not None]
    assert ids == ["BR-04"]
    assert none.structured_content == {"query": "balance zebra", "matches": []}
    assert empty.structured_content == {"query": "   ", "matches": []}


# --------------------------------------------------------------------------- raise_question


@pytest.fixture
def db_engine(tmp_path: Path) -> Iterator[Engine]:
    # A file database, so the stdio test's subprocess sees the same rows.
    eng = create_engine(f"sqlite:///{(tmp_path / 'factory.db').as_posix()}")

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def context(db_engine: Engine) -> QuestionContext:
    with Session(db_engine) as session, session.begin():
        run = Run()
        story = Story(run=run, jira_key="APP-2", title="Story")
        task = Task(story=story, jira_key="APP-3", title="Task", risk=Risk.LOW)
        session.add(run)
        session.flush()
        return QuestionContext(run.id, story.id, task.id)


def _escalations(engine: Engine) -> list[Escalation]:
    with Session(engine) as session:
        return list(session.scalars(select(Escalation)))


def _ask(
    pack: Path, engine: Engine | None, context: QuestionContext | None, args: dict[str, Any]
) -> CallToolResult:
    recorder = None
    if engine is not None and context is not None:
        recorder = database_recorder(get_session_factory(engine), context)
    server = create_spec_server(build_spec_index(pack), recorder)

    async def go() -> CallToolResult:
        async with Client(server) as client:
            return await client.call_tool("raise_question", args)

    return _run(go)


QUESTION: dict[str, Any] = {
    "code": "STUCK-CONFLICT",
    "ids": ["AC-001", "BR-01"],
    "question": "AC-001 says 8 days triggers a download; does the 7 days of BR-01 include day 7?",
    "options": ["Stale after 7 full days", "Stale from day 7"],
}


def test_raise_question_writes_an_open_escalation_row(
    pack: Path, db_engine: Engine, context: QuestionContext
) -> None:
    result = _ask(pack, db_engine, context, QUESTION)

    rows = _escalations(db_engine)
    assert len(rows) == 1
    row = rows[0]
    assert (row.run_id, row.story_id, row.task_id) == (
        context.run_id,
        context.story_id,
        context.task_id,
    )
    assert row.kind is EscalationKind.ESCALATION
    assert row.status is EscalationStatus.OPEN
    assert row.stop_code is StopCode.CONFLICT
    assert row.ids == ["AC-001", "BR-01"]
    assert row.question == QUESTION["question"]
    assert row.options == QUESTION["options"]
    assert row.issue_ref is None
    assert row.answer is None

    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content[STOP_KEY] is True
    assert result.structured_content["escalation_id"] == str(row.id)
    assert result.structured_content["stop_code"] == "STUCK-CONFLICT"
    assert "Stop work" in result.structured_content["message"]
    assert json.loads(_text(result)) == result.structured_content


def test_raise_question_cleans_ids_and_options(
    pack: Path, db_engine: Engine, context: QuestionContext
) -> None:
    _ask(
        pack,
        db_engine,
        context,
        {
            "code": " STUCK-MISSING-INFO ",
            "ids": [" BR-02", "BR-02 "],
            "question": "  Which cache directory on Windows?  ",
            "options": [],
        },
    )

    (row,) = _escalations(db_engine)
    assert row.stop_code is StopCode.MISSING_INFO
    assert row.ids == ["BR-02"]
    assert row.question == "Which cache directory on Windows?"
    assert row.options == []


ALLOWED = "STUCK-MISSING-INFO, STUCK-CONFLICT, STUCK-POLICY, STUCK-SAFETY"


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        (
            {"code": "STUCK-RETRY-LIMIT"},
            f"STUCK-RETRY-LIMIT is detected by the factory, not raised by agents; "
            f"use one of {ALLOWED}",
        ),
        ({"code": "STUCK-HELP"}, f"Unknown stop code 'STUCK-HELP'; use one of {ALLOWED}"),
        ({"ids": ["BR-01"]}, "STUCK-CONFLICT must cite both conflicting IDs (at least two)"),
        ({"ids": ["BR-01", "BR-99", "AC-777"]}, "ID not found: BR-99, AC-777"),
        ({"ids": ["BR-01", " "]}, "ids must not contain empty strings"),
        ({"options": ["yes", ""]}, "options must not contain empty strings"),
        ({"question": "  "}, "question must not be empty"),
    ],
)
def test_invalid_question_returns_error_and_writes_nothing(
    pack: Path,
    db_engine: Engine,
    context: QuestionContext,
    changes: dict[str, Any],
    error: str,
) -> None:
    result = _ask(pack, db_engine, context, {**QUESTION, **changes})

    assert result.is_error is False
    assert result.structured_content == {"error": error}
    assert _escalations(db_engine) == []


def test_raise_question_without_a_recorder_returns_error(pack: Path) -> None:
    result = _ask(pack, None, None, QUESTION)

    assert result.structured_content is not None
    assert "not connected to a run" in result.structured_content["error"]
    assert STOP_KEY not in result.structured_content


def test_validate_question_rejects_a_single_string_list() -> None:
    with pytest.raises(QuestionError, match="must be a list of strings"):
        validate_question("STUCK-MISSING-INFO", "BR-01", "Why?", [])


def test_question_stop_codes_are_the_person_decisions() -> None:
    assert set(QUESTION_STOP_CODES) == {
        StopCode.MISSING_INFO,
        StopCode.CONFLICT,
        StopCode.POLICY,
        StopCode.SAFETY,
    }


def test_spec_mcp_config_passes_context_and_env(pack: Path) -> None:
    run_id, story_id, task_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    config = spec_mcp_config(
        pack,
        python="python",
        context=QuestionContext(run_id, story_id, task_id),
        env={"DATABASE_URL": "postgresql+psycopg://x@db/factory"},
    )

    assert config["spec"]["args"] == [
        "-m",
        "factory.spec.mcp_server",
        "--pack",
        str(pack),
        "--run-id",
        str(run_id),
        "--story-id",
        str(story_id),
        "--task-id",
        str(task_id),
    ]
    assert config["spec"]["env"] == {"DATABASE_URL": "postgresql+psycopg://x@db/factory"}
    run_only = spec_mcp_config(pack, python="python", context=QuestionContext(run_id))
    assert run_only["spec"]["args"][-2:] == ["--run-id", str(run_id)]
    assert "env" not in run_only["spec"]


def test_main_rejects_task_id_without_run_id(pack: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--pack", str(pack), "--task-id", str(uuid.uuid4())])
    assert exc.value.code == 2


def test_raise_question_over_stdio_writes_to_the_database(
    pack: Path, db_engine: Engine, context: QuestionContext
) -> None:
    url = db_engine.url.render_as_string(hide_password=False)
    entry = spec_mcp_config(
        pack, python=sys.executable, context=context, env={"DATABASE_URL": url}
    )["spec"]
    params = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"])

    async def go() -> CallToolResult:
        async with Client(params) as client:
            return await client.call_tool("raise_question", QUESTION)

    result = _run(go)
    (row,) = _escalations(db_engine)
    assert result.structured_content is not None
    assert result.structured_content[STOP_KEY] is True
    assert result.structured_content["escalation_id"] == str(row.id)
    assert row.task_id == context.task_id
