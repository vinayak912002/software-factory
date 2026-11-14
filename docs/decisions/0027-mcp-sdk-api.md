# 0027 · MCP SDK API and the spec server's `get_rule` / `get_criteria`

- Date: 2026-11-14
- Status: Accepted (interpretations; the owner may overturn any of them)
- Brief sections: 7.3
- Builds on: decisions 0026 (OpenHands SDK, `mcp_config`), E0-S6-T2's `SpecIndex`
- Task: E1-S3-T1

## Context

E1-S3-T1 serves `get_rule(id)` and `get_criteria(id)` from the spec index over MCP. Brief rule 4 says to confirm the library API from the installed source. The pinned package is `mcp==2.3.0`, a major version past v1, so v1 examples (`FastMCP`) do not apply.

## Confirmed API (installed `mcp` 2.3.0, `fastmcp` 4.1.8 used by `openhands-sdk`)

| What | Confirmed | Source |
|---|---|---|
| Server class | `FastMCP` is gone. `mcp.server.fastmcp` raises `ModuleNotFoundError` pointing at `from mcp.server.mcpserver import MCPServer` | `mcp/server/fastmcp.py`, `mcp/server/mcpserver/__init__.py` |
| Constructor | `MCPServer(name=None, title=None, description=None, instructions=None, ..., *, tools=None, ...)` | `mcpserver/server.py` |
| Registering tools | `server.add_tool(fn, name=, title=, description=, annotations=, icons=, meta=, structured_output=)`, or the `@server.tool()` decorator (bare `@server.tool` raises `TypeError`). The input schema comes from the function's signature | `mcpserver/server.py` |
| Return conversion | A `dict[str, Any]` return gives `structured_content` = the dict, output schema `{"type": "object", "additionalProperties": true}`, and one text block holding `pydantic_core.to_json(result, indent=2)` | `mcpserver/utilities/func_metadata.py` `convert_result`, `_create_output_model`, `_convert_to_content` |
| Errors | An exception in a tool becomes `CallToolResult(is_error=True, content=[str(exc)])`; argument validation failures do too. Nothing propagates to the client | `mcpserver/server.py` `_handle_call_tool` |
| Running | `server.run("stdio")` calls `anyio.run(self.run_stdio_async)`. Also `"sse"` and `"streamable-http"` | `mcpserver/server.py` |
| Test client | `mcp.Client(server)` connects in-process to an `MCPServer`; `Client(StdioServerParameters(command=, args=))` launches a subprocess. `await client.list_tools()`, `await client.call_tool(name, args)` | `mcp/client/client.py` |

### How OpenHands agents connect (confirmed, extends 0026)

- `Agent(mcp_config={"spec": {"command": ..., "args": [...]}})`; each server entry validates as `openhands.sdk.mcp.MCPServer` (`command`, `args`, `env`, `cwd`, or `url`). Stdio needs `command`.
- The SDK's client is `fastmcp`'s. `create_mcp_tools(config)` launched our module over stdio and listed `['get_rule', 'get_criteria']` (probe, real pack).
- **The agent sees only the text blocks.** `MCPToolObservation.from_call_tool_result` copies `TextContent` and `ImageContent` and drops `structured_content` (`openhands/sdk/mcp/definition.py`). So the JSON text block is what the model reads. A probe through the OpenHands tool executor showed `{"id": "BR-01", "text": "**BR-01** One or more ...` and `{"error": "ID not found: BR-99"}`, both with `is_error=False`.

## Decisions

1. **Result shape.** A found ID returns `{"id", "text", "file", "section_heading", "linked_ids"}`, straight from the `ParsedEntry` (text unchanged). An unknown ID returns `{"error": "ID not found: <id>"}` as a normal result (`is_error` false), as the plan says.
2. **Each tool serves one ID kind** (flag if wrong). `get_rule` serves `BR-` IDs and `get_criteria` serves `AC-` IDs. Asking the wrong tool returns an error that names the right one (`"AC-001 is an acceptance criterion, not a rule; use get_criteria"`), so an agent can recover. Anything else that is not defined (including lowercase `br-01`) is `ID not found`. Surrounding whitespace is stripped.
3. **Launching.** `python -m factory.spec.mcp_server --pack <pack-dir>` builds the index at start and serves stdio. `spec_mcp_config(pack_path, python=)` returns the `mcp_config` entry for `OpenHandsAgentRunner(mcp_config=...)`. In the builder container, `python` is the container's interpreter and `pack_path` is `/pack`. Stdio keeps the server in the agent's container, so it needs no network on `builder-net` (0026). The container image must therefore install the `factory` package (or at least `factory.spec`) and `mcp` (E1-S5-T1).
4. **The index is built once per server process.** The pack is read-only during a run.
