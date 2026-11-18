"""The builder image's fixed paths, as an agent inside the container sees them.

``containers/builder/Dockerfile`` creates these (brief §7.13, decisions 0029, 0031). They
are Linux paths in every mode, so they are plain strings, never :class:`pathlib.Path`,
which would turn them into Windows paths on a Windows host.
"""

from __future__ import annotations

from typing import Any

#: Tag the image is built as: ``docker build -f containers/builder/Dockerfile -t ... .``
IMAGE = "factory-builder"

#: The story's worktree, read-write; the app repository's root.
WORKSPACE = "/workspace"
#: The pack snapshot, read-only.
PACK = "/pack"
#: The current task's bundle, read-only.
BUNDLE = "/bundle"
#: The task's questions directory, read-write; ``raise_question`` writes here.
QUESTIONS = "/questions"
#: The session's guard policy, inside the read-only bundle mount (decision 0032).
GUARD_POLICY = f"{BUNDLE}/guard-policy.json"

#: The image's Python, with the factory and the OpenHands SDK installed.
PYTHON = "/opt/factory/.venv/bin/python"
#: Guard scripts, owned by root and read-only to the agent.
HOOKS = "/opt/factory/hooks"
#: The app's test tools (pytest, ruff, mypy), in their own venv apart from the factory's
#: (decision 0076). Root-owned and read-only, like ``/opt/factory``.
APP_TOOLS_BIN = "/opt/app-tools/bin"
#: ``PATH`` in test-run containers: the app tools first, never the factory's venv, so a
#: test command's ``python`` is the tools venv's. Session containers keep the image's PATH,
#: which also puts the app tools first, then the factory's venv (decision 0081).
TEST_RUN_PATH = f"{APP_TOOLS_BIN}:/usr/local/bin:/usr/bin:/bin"

#: The internal Docker network sessions run on: it reaches the LLM proxy and nothing else
#: (docker-compose.yml; decisions 0026, 0031).
NETWORK = "builder-net"

#: The non-root user every session runs as, with the uid and gid the Dockerfile gives it.
USER = "builder"
UID = 10001
GID = 10001
#: That user's home, and the scratch folder. With ``--read-only`` both are tmpfs mounts.
HOME = "/home/builder"
TMP = "/tmp"


def spec_server_config() -> dict[str, dict[str, Any]]:
    """The ``mcp_config`` that starts the spec server inside the builder container."""
    # Imported here so the guard hooks, which import this module, stay fast to start.
    from factory.spec.mcp_server import spec_mcp_config

    return spec_mcp_config(PACK, python=PYTHON, questions_dir=QUESTIONS)
