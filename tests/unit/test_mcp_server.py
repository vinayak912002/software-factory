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
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters
from mcp_types import CallToolResult, TextContent

from factory.spec import build_spec_index
from factory.spec.mcp_server import create_spec_server, spec_mcp_config

RULES = """# 02 Business Rules

Rules are numbered `BR-01` onwards.

## Cache

**BR-01** Pages are cached for 7 days.
A stale page is refreshed on the next lookup.

**BR-02** The cache lives under the user's cache directory.

## Network

**BR-03** A failed download leaves the cache unchanged. See BR-01.
"""

CRITERIA = """# 03 Acceptance Criteria

| ID | Criterion | Rules |
|---|---|---|
| AC-001 | A page cached 8 days ago is downloaded again. | BR-01 |
| AC-002 | A failed download keeps the old page. | BR-03, BR-01 |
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


def test_lists_exactly_the_two_tools_with_a_required_string_id(pack: Path) -> None:
    server = create_spec_server(build_spec_index(pack))

    async def go() -> list[Any]:
        async with Client(server) as client:
            return list((await client.list_tools()).tools)

    tools = {t.name: t for t in _run(go)}
    assert set(tools) == {"get_rule", "get_criteria"}
    for tool in tools.values():
        assert tool.input_schema["required"] == ["id"]
        assert tool.input_schema["properties"]["id"]["type"] == "string"
        assert tool.description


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
