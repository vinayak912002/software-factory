"""Guard (brief §7.7): block reads of .env files, *secret* paths, holdout/, and
the environment.

Runs as an OpenHands PreToolUse hook in the builder container (decision 0032)::

    /opt/factory/.venv/bin/python -I /opt/factory/hooks/guard_secrets.py \
        --policy /bundle/guard-policy.json

The hook event arrives as JSON on stdin. Exit 0 allows the tool call. Exit 2 blocks it,
with a deny JSON on stdout. Any failure exits 2, because the SDK blocks on exit 2 only.
The check itself is ``factory.agents.guard_checks.check_secrets``.
"""

import sys

try:
    from factory.agents.guards import run_hook
except BaseException as exc:  # a guard that cannot start must block
    sys.stdout.write('{"decision": "deny", "reason": "guard_secrets could not start"}\n')
    sys.stderr.write(f"guard_secrets could not start: {exc!r}\n")
    sys.exit(2)

sys.exit(run_hook("secrets", sys.argv[1:]))
