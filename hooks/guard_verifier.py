"""Guard (brief §7.9, decision 0087): the holdout test writer reads only /holdout and
/api-contract and writes only under /verifier/tests.

Runs as an OpenHands PreToolUse hook on every tool in the verifier container::

    /opt/factory/.venv/bin/python -I /opt/factory/hooks/guard_verifier.py \
        --policy /bundle/guard-policy.json

The hook event arrives as JSON on stdin. Exit 0 allows the tool call. Exit 2 blocks it,
with a deny JSON on stdout. Any failure exits 2, because the SDK blocks on exit 2 only.
The check itself is ``factory.agents.verifier_guard.check_verifier``.
"""

import sys

try:
    from factory.agents.verifier_guard import run_verifier_hook
except BaseException as exc:  # a guard that cannot start must block
    sys.stdout.write('{"decision": "deny", "reason": "guard_verifier could not start"}\n')
    sys.stderr.write(f"guard_verifier could not start: {exc!r}\n")
    sys.exit(2)

sys.exit(run_verifier_hook(sys.argv[1:]))
