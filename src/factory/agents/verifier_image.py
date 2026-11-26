"""The verifier image's fixed paths, as a session inside the container sees them.

``containers/verifier/Dockerfile`` creates these (brief §7.9, §7.13; decision 0087). The
image is built ``FROM factory-builder``, so the factory's runtime and hooks are the
builder's, at the same root-owned, read-only paths. Like :mod:`builder_image`, these are
Linux paths in every mode, so they are plain strings.

The verifier never mounts a worktree: no ``/workspace``, no ``/pack``, no ``/questions``.
"""

from __future__ import annotations

from factory.agents import builder_image

#: Tag the image is built as: ``docker build -t factory-verifier containers/verifier/``.
IMAGE = "factory-verifier"

#: The run's hidden-scenario snapshot (``<workspace_root>/holdout/<pack-sha>/``), read-only.
HOLDOUT = "/holdout"
#: The API contract staged for the run (``verifier/<run-id>/api-contract/``), read-only.
API_CONTRACT = "/api-contract"
#: The verifier's folder. In a holdout-writer session only ``tests/`` is mounted in it.
VERIFIER = "/verifier"
#: The holdout tests (``verifier/<run-id>/tests/``), read-write for the writer.
TESTS = f"{VERIFIER}/tests"
#: The session's bundle and guard policy, read-only (as in the builder image).
BUNDLE = builder_image.BUNDLE
GUARD_POLICY = builder_image.GUARD_POLICY

PYTHON = builder_image.PYTHON
HOOKS = builder_image.HOOKS

#: The network a holdout-writer session runs on: it reaches the LLM proxy only.
NETWORK = builder_image.NETWORK

#: The non-root user that alone reads the hidden scenarios (§7.13), apart from ``builder``.
USER = "verifier"
UID = 10002
GID = 10002
HOME = "/home/verifier"
TMP = builder_image.TMP
