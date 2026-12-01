#!/usr/bin/env python3
"""SessionStart hook: injects build progress into every Claude Code session.

Reads docs/build-progress.md and outputs the status table, Next task line,
and the latest entry as additionalContext for Claude.
"""

import json
import re
import sys
from pathlib import Path


def read_progress() -> str:
    progress_path = Path(__file__).parent.parent / "docs" / "build-progress.md"
    if not progress_path.exists():
        return "docs/build-progress.md not found — this may be the planning session."

    text = progress_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Extract status table (lines between first | and blank line after table)
    table_lines: list[str] = []
    in_table = False
    for line in lines:
        if line.startswith("|"):
            in_table = True
            table_lines.append(line)
        elif in_table:
            break

    # Extract "Next task:" line
    next_task_line = ""
    for line in lines:
        if line.strip().startswith("Next task:"):
            next_task_line = line.strip()
            break

    # Extract latest entry: everything from the first "## " heading to the next one
    latest_entry_lines: list[str] = []
    in_entry = False
    for line in lines:
        if re.match(r"^## \d{4}-\d{2}-\d{2}", line):
            if in_entry:
                break  # stop at the second entry
            in_entry = True
            latest_entry_lines.append(line)
        elif in_entry:
            latest_entry_lines.append(line)

    parts = []
    if table_lines:
        parts.append("## Build status\n" + "\n".join(table_lines))
    if next_task_line:
        parts.append(next_task_line)
    if latest_entry_lines:
        parts.append("## Latest progress entry\n" + "\n".join(latest_entry_lines))

    return "\n\n".join(parts) if parts else "No progress entries yet."


#: For a person who got the factory to set it up or test it, not to build it further.
SETUP_NOTE = (
    "If the person is setting up, running, or testing the factory (for example from a "
    "zip someone gave them) rather than continuing its build, follow docs/setup.md "
    "instead of the build steps below, and do not start the 'Next task'."
)


def main() -> None:
    # Read stdin (hook event JSON) — not required for our output
    try:
        _event = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, ValueError):
        _event = {}

    context = read_progress()

    output = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": (
                "=== SOFTWARE FACTORY SESSION START ===\n\n"
                + SETUP_NOTE
                + "\n\n"
                + context
                + "\n\n=== END OF PROGRESS SUMMARY ==="
            ),
        }
    }
    print(json.dumps(output))


if __name__ == "__main__":
    main()
