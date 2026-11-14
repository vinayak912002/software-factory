"""Guard (brief §7.7): block file edits outside the session's files, in locked
tests, in .git/, or outside /workspace.

Runs as an OpenHands PreToolUse hook in the builder container (decision 0032)::

    /opt/factory/.venv/bin/python -I /opt/factory/hooks/guard_edit.py \
        --policy /bundle/guard-policy.json

The hook event arrives as JSON on stdin. Exit 0 allows the tool call. Exit 2 blocks it,
with a deny JSON on stdout. Any failure exits 2, because the SDK blocks on exit 2 only.
The check itself is ``factory.agents.guard_checks.check_edit``.
"""

import sys

try:
    from factory.agents.guards import run_hook
except BaseException as exc:  # a guard that cannot start must block
    sys.stdout.write('{"decision": "deny", "reason": "guard_edit could not start"}\n')
    sys.stderr.write(f"guard_edit could not start: {exc!r}\n")
    sys.exit(2)

sys.exit(run_hook("edit", sys.argv[1:]))
