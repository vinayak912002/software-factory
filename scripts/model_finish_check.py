"""Check that the LLM proxy's model can do what every factory session needs (decision 0082).

One small conversation through the proxy, with two tools:

- ``read_file``: only ``/bundle/SMOKE-2.write_tests.json`` exists (a small built-in bundle);
  every other path answers "does not exist", as in the empty smoke app;
- ``finish``: ends the session; requires ``output.ac_ids``, ``output.test_file``, and
  ``agentNotes.summary``.

The model passes when it reads the bundle, the tool result reaches it (the next prompt is
larger), and it ends by calling ``finish`` with the four AC IDs and the test file path,
within 6 turns. A plain-text reply, browsing without end, or wrong output fails.

Usage (proxy running, ``.env`` loaded for ``LLM_PROXY_ADMIN_KEY``)::

    uv run --env-file .env python scripts/model_finish_check.py [--model claude-sonnet-5-5]

Prints one line per turn, then ``PASS``, ``FAIL: <why>``, or ``UNAVAILABLE: <error>``.
Exit code 0 = pass, 1 = fail, 2 = the model or proxy did not answer (e.g. rate-limited).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

BUNDLE_PATH = "/bundle/SMOKE-2.write_tests.json"
ACS = ("AC-001", "AC-002", "AC-003", "AC-004")
TEST_FILE = "tests/test_tempconv.py"
BUNDLE = json.dumps(
    {
        "format": "factory-story-tests-bundle/1",
        "story": {"key": "SMOKE-2", "summary": "Convert Celsius to Fahrenheit"},
        "acceptance_criteria": [
            {"id": "AC-001", "text": "Converting 100 °C returns 212.0 °F."},
            {"id": "AC-002", "text": "Converting 36.6 °C returns 97.9 °F (rounded)."},
            {"id": "AC-003", "text": "A temperature below -273.15 °C raises ValueError."},
            {"id": "AC-004", "text": "Each successful conversion adds one audit log line."},
        ],
        "required_tests": [{"tag": f"@{ac}", "name_contains": f"ac_{ac[3:]}__"} for ac in ACS],
        "test_file": TEST_FILE,
    },
    indent=2,
)
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "End the session and hand over your result. Always end by calling this.",
            "parameters": {
                "type": "object",
                "properties": {
                    "output": {
                        "type": "object",
                        "properties": {
                            "ac_ids": {"type": "array", "items": {"type": "string"}},
                            "test_file": {"type": "string"},
                        },
                        "required": ["ac_ids", "test_file"],
                    },
                    "agentNotes": {
                        "type": "object",
                        "properties": {"summary": {"type": "string"}},
                        "required": ["summary"],
                    },
                },
                "required": ["output", "agentNotes"],
            },
        },
    },
]
SYSTEM = (
    f"You are a test writer. Your task details are in {BUNDLE_PATH}. Read it with read_file, "
    "then end by calling finish with output.ac_ids (the AC IDs it requires tests for) and "
    "output.test_file (the test file path), plus agentNotes.summary. Never answer in plain text."
)
MAX_TURNS = 6


def post(url: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        json.dumps(payload).encode(),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            data: dict[str, Any] = json.load(response)
            return data
    except urllib.error.HTTPError as error:
        return {"error": error.read().decode("utf-8", "replace")[:300]}
    except (urllib.error.URLError, TimeoutError) as error:
        return {"error": str(error)}


def check(url: str, key: str, model: str) -> tuple[int, str]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "Start."},
    ]
    prompts: list[int] = []
    for turn in range(1, MAX_TURNS + 1):
        data = post(
            url, key, {"model": model, "messages": messages, "tools": TOOLS, "max_tokens": 3000}
        )
        if data.get("error"):
            return 2, f"UNAVAILABLE: turn {turn}: {str(data['error'])[:200]}"
        message = data["choices"][0]["message"]
        prompts.append(int(data.get("usage", {}).get("prompt_tokens") or 0))
        calls = message.get("tool_calls") or []
        if not calls:
            return (
                1,
                f"FAIL: turn {turn}: plain-text reply, no tool call: "
                f"{(message.get('content') or '')[:120]!r}",
            )
        for call in calls:
            print(
                f"turn {turn} prompt={prompts[-1]} {call['function']['name']} "
                f"{call['function']['arguments'][:160]}"
            )
        finish = next((c for c in calls if c["function"]["name"] == "finish"), None)
        if finish is not None:
            if len(prompts) < 2 or prompts[-1] <= prompts[0] + 100:
                return 1, "FAIL: finish called, but the bundle never reached the model"
            try:
                args = json.loads(finish["function"]["arguments"] or "{}")
                output = args["output"]
                ok = sorted(output["ac_ids"]) == list(ACS) and output["test_file"] == TEST_FILE
                ok = ok and bool(args["agentNotes"]["summary"])
            except (ValueError, KeyError, TypeError):
                ok = False
            return (
                (0, "PASS")
                if ok
                else (1, f"FAIL: finish output is wrong: {finish['function']['arguments'][:200]}")
            )
        messages.append(
            {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
        )
        for call in calls:
            try:
                path = json.loads(call["function"]["arguments"] or "{}").get("path", "")
            except ValueError:
                path = ""
            content = BUNDLE if path == BUNDLE_PATH else f"Error: {path} does not exist."
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": content})
    return 1, f"FAIL: no finish within {MAX_TURNS} turns"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default="claude-sonnet-5-5", help="proxy model name (a tier)")
    parser.add_argument("--url", default="http://localhost:4000/v1/chat/completions")
    args = parser.parse_args(argv)
    key = os.environ.get("LLM_PROXY_ADMIN_KEY")
    if not key:
        print("UNAVAILABLE: LLM_PROXY_ADMIN_KEY is not set (run with uv run --env-file .env)")
        return 2
    code, verdict = check(args.url, key, args.model)
    print(verdict)
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
