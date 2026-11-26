# syntax=docker/dockerfile:1
#
# Verifier image (brief §7.9, §7.13, §9; decision 0087): the only image that ever mounts
# the hidden scenarios. It is the builder image plus a separate non-root `verifier` user,
# so it has the same base, the same factory runtime, and the same root-owned hooks
# (including hooks/guard_verifier.py). Build the builder image first:
#   docker build -f containers/builder/Dockerfile -t factory-builder .
#   docker build -t factory-verifier containers/verifier/
#
# Mount points. The orchestrator passes them to docker run (VerifierContainerExecutor);
# they are not VOLUMEs, so a forgotten mount fails loudly:
#   /holdout        <workspace_root>/holdout/<pack-sha>/, read-only
#   /api-contract   <workspace_root>/verifier/<run-id>/api-contract/, read-only
#   /verifier/tests <workspace_root>/verifier/<run-id>/tests/, read-write (the holdout writer)
#   /bundle         the session's bundle and guard policy, read-only
# Running the holdout tests (E4-S2-T2, decision 0088) mounts instead:
#   /verifier/tests   the written tests, read-only
#   /verifier/runner  the factory's pytest runner (holdout_pytest.py), read-only
#   /verifier/results <workspace_root>/verifier/<run-id>/scenarios/<label>/, read-write
# There is no /workspace mount: the verifier never sees a worktree. The test run calls
# staging over verifier.network (default staging.network); the holdout writer's session
# runs on builder-net, which reaches only the LLM proxy.

ARG BUILDER_IMAGE=factory-builder
FROM ${BUILDER_IMAGE}

USER root

# The verifier user owns only its home and the tests folder. /holdout and /api-contract
# are root-owned mount points, mounted read-only.
RUN set -eux; \
    useradd --create-home --uid 10002 --user-group --shell /bin/bash verifier; \
    install -d -m 0755 /holdout /api-contract /verifier /verifier/runner /verifier/results; \
    install -d -m 0755 -o verifier -g verifier /verifier/tests

USER verifier
WORKDIR /verifier/tests

# One holdout-writer session (decision 0087): the request arrives on stdin, the outcome is
# the single FACTORY-SESSION-OUTCOME line on stdout, as in the builder image.
CMD ["/opt/factory/.venv/bin/python", "-I", "-m", "factory.release.verifier"]
