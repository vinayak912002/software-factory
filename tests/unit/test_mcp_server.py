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
    ImportResult,
    QuestionContext,
    QuestionError,
    QuestionRecorder,
    database_recorder,
    file_recorder,
    import_questions,
    questions_dir,
    validate_question,
    write_question_file,
)
from factory.spec import build_spec_index
from factory.spec.mcp_server import STOP_KEY, create_spec_server, spec_mcp_config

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


def _ask(pack: Path, recorder: QuestionRecorder | None, args: dict[str, Any]) -> CallToolResult:
    server = create_spec_server(build_spec_index(pack), recorder)

    async def go() -> CallToolResult:
        async with Client(server) as client:
            return await client.call_tool("raise_question", args)

    return _run(go)


def _import(
    directory: Path, engine: Engine, context: QuestionContext, pack: Path | None = None
) -> ImportResult:
    known = None
    if pack is not None:
        index = build_spec_index(pack)
        known = lambda ident: ident in index.all_ids()  # noqa: E731
    return import_questions(directory, get_session_factory(engine), context, known)


QUESTION: dict[str, Any] = {
    "code": "STUCK-CONFLICT",
    "ids": ["AC-001", "BR-01"],
    "question": "AC-001 says 8 days triggers a download; does the 7 days of BR-01 include day 7?",
    "options": ["Stale after 7 full days", "Stale from day 7"],
}

ALLOWED = "STUCK-MISSING-INFO, STUCK-CONFLICT, STUCK-POLICY, STUCK-SAFETY"


def test_raise_question_writes_a_question_file_and_returns_a_stop_signal(
    pack: Path, tmp_path: Path
) -> None:
    questions = tmp_path / "rpi" / "S-1" / "T-1" / "questions"
    result = _ask(pack, file_recorder(questions), QUESTION)

    files = list(questions.iterdir())
    assert len(files) == 1
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content[STOP_KEY] is True
    assert result.structured_content["stop_code"] == "STUCK-CONFLICT"
    assert "Stop work" in result.structured_content["message"]
    escalation_id = result.structured_content["escalation_id"]
    assert files[0].name == f"{escalation_id}.json"
    assert json.loads(files[0].read_text(encoding="utf-8")) == {
        "escalation_id": escalation_id,
        "code": "STUCK-CONFLICT",
        "ids": ["AC-001", "BR-01"],
        "question": QUESTION["question"],
        "options": QUESTION["options"],
    }
    assert json.loads(_text(result)) == result.structured_content


def test_import_writes_an_open_escalation_row_with_the_file_id(
    pack: Path, tmp_path: Path, db_engine: Engine, context: QuestionContext
) -> None:
    questions = tmp_path / "questions"
    asked = _ask(pack, file_recorder(questions), QUESTION)
    assert asked.structured_content is not None

    result = _import(questions, db_engine, context, pack)

    (row,) = _escalations(db_engine)
    assert result.imported == [row.id]
    assert result.invalid == []
    assert str(row.id) == asked.structured_content["escalation_id"]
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


def test_import_twice_adds_nothing_the_second_time(
    pack: Path, tmp_path: Path, db_engine: Engine, context: QuestionContext
) -> None:
    questions = tmp_path / "questions"
    _ask(pack, file_recorder(questions), QUESTION)
    _ask(pack, file_recorder(questions), {**QUESTION, "code": "STUCK-MISSING-INFO"})

    first = _import(questions, db_engine, context)
    second = _import(questions, db_engine, context)

    assert len(first.imported) == 2
    assert second.imported == []
    assert sorted(second.already_imported) == sorted(first.imported)
    assert len(_escalations(db_engine)) == 2


def test_import_of_a_missing_directory_imports_nothing(
    tmp_path: Path, db_engine: Engine, context: QuestionContext
) -> None:
    result = _import(tmp_path / "nope", db_engine, context)

    assert result == ImportResult()


def _good_file(directory: Path) -> tuple[Path, dict[str, Any]]:
    raised = write_question_file(
        directory, validate_question("STUCK-MISSING-INFO", ["BR-02"], "Which directory?", [])
    )
    path = directory / f"{raised.escalation_id}.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("tamper", "problem"),
    [
        (lambda p, d: p.rename(p.with_name("question.json")), "file name is not"),
        (lambda p, d: p.write_text("{not json", encoding="utf-8"), "unreadable question file"),
        (lambda p, d: p.write_text(json.dumps([1]), encoding="utf-8"), "keys must be exactly"),
        (
            lambda p, d: p.write_text(json.dumps({**d, "run_id": "x"}), encoding="utf-8"),
            "keys must be exactly",
        ),
        (
            lambda p, d: p.write_text(
                json.dumps({**d, "escalation_id": str(uuid.uuid4())}), encoding="utf-8"
            ),
            "escalation_id does not match the file name",
        ),
        (
            lambda p, d: p.write_text(json.dumps({**d, "code": "STUCK-LIMIT"}), encoding="utf-8"),
            "STUCK-LIMIT is detected by the factory",
        ),
        (
            lambda p, d: p.write_text(json.dumps({**d, "ids": "BR-02"}), encoding="utf-8"),
            "ids must be a list of strings",
        ),
        (
            lambda p, d: p.write_text(json.dumps({**d, "ids": ["BR-77"]}), encoding="utf-8"),
            "ID not found: BR-77",
        ),
    ],
)
def test_import_reports_tampered_files_and_imports_none(
    pack: Path,
    tmp_path: Path,
    db_engine: Engine,
    context: QuestionContext,
    tamper: Callable[[Path, dict[str, Any]], object],
    problem: str,
) -> None:
    questions = tmp_path / "questions"
    path, data = _good_file(questions)
    tamper(path, data)

    result = _import(questions, db_engine, context, pack)

    assert result.imported == []
    assert len(result.invalid) == 1
    assert problem in result.invalid[0][1]
    assert _escalations(db_engine) == []


def test_import_ignores_temporary_files(
    tmp_path: Path, db_engine: Engine, context: QuestionContext
) -> None:
    questions = tmp_path / "questions"
    questions.mkdir()
    (questions / f".{uuid.uuid4()}.json.tmp").write_text("{", encoding="utf-8")

    assert _import(questions, db_engine, context) == ImportResult()


def test_database_recorder_writes_the_row_directly(
    pack: Path, db_engine: Engine, context: QuestionContext
) -> None:
    result = _ask(pack, database_recorder(get_session_factory(db_engine), context), QUESTION)

    (row,) = _escalations(db_engine)
    assert result.structured_content is not None
    assert result.structured_content["escalation_id"] == str(row.id)
    assert row.task_id == context.task_id


def test_raise_question_cleans_ids_and_options(pack: Path, tmp_path: Path) -> None:
    questions = tmp_path / "questions"
    _ask(
        pack,
        file_recorder(questions),
        {
            "code": " STUCK-MISSING-INFO ",
            "ids": [" BR-02", "BR-02 "],
            "question": "  Which cache directory on Windows?  ",
            "options": [],
        },
    )

    (path,) = questions.iterdir()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["code"] == "STUCK-MISSING-INFO"
    assert data["ids"] == ["BR-02"]
    assert data["question"] == "Which cache directory on Windows?"
    assert data["options"] == []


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
    pack: Path, tmp_path: Path, changes: dict[str, Any], error: str
) -> None:
    questions = tmp_path / "questions"
    result = _ask(pack, file_recorder(questions), {**QUESTION, **changes})

    assert result.is_error is False
    assert result.structured_content == {"error": error}
    assert not questions.exists()


def test_raise_question_without_a_recorder_returns_error(pack: Path) -> None:
    result = _ask(pack, None, QUESTION)

    assert result.structured_content is not None
    assert "nowhere to record questions" in result.structured_content["error"]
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


def test_questions_dir_is_inside_the_task_rpi_dir(tmp_path: Path) -> None:
    rpi = tmp_path / "runs" / "R" / "rpi" / "S" / "T"

    assert questions_dir(rpi) == rpi / "questions"


def test_spec_mcp_config_passes_the_questions_dir(pack: Path) -> None:
    config = spec_mcp_config(pack, python="python", questions_dir="/questions")

    assert config == {
        "spec": {
            "command": "python",
            "args": [
                "-m",
                "factory.spec.mcp_server",
                "--pack",
                str(pack),
                "--questions-dir",
                "/questions",
            ],
        }
    }


def test_raise_question_over_stdio_then_import(
    pack: Path, tmp_path: Path, db_engine: Engine, context: QuestionContext
) -> None:
    # The way a builder session runs: the server writes the file, the factory imports it.
    questions = tmp_path / "questions"
    entry = spec_mcp_config(pack, python=sys.executable, questions_dir=questions)["spec"]
    params = StdioServerParameters(command=entry["command"], args=entry["args"])

    async def go() -> CallToolResult:
        async with Client(params) as client:
            return await client.call_tool("raise_question", QUESTION)

    asked = _run(go)
    result = _import(questions, db_engine, context, pack)

    (row,) = _escalations(db_engine)
    assert asked.structured_content is not None
    assert asked.structured_content[STOP_KEY] is True
    assert asked.structured_content["escalation_id"] == str(row.id)
    assert result.imported == [row.id]
    assert row.task_id == context.task_id
