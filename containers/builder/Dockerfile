# syntax=docker/dockerfile:1
#
# Builder image: runs one agent session inside the container (decisions 0026, 0073), with
# the factory's own code for the spec MCP server and the agent loop (decision 0031).
#
# Build from the repository root; containers/builder/Dockerfile.dockerignore is the
# allow-list for the context:
#   docker build -f containers/builder/Dockerfile -t factory-builder .
#
# Mount points (brief §7.13 plus decision 0029). The orchestrator passes them to docker run;
# they are not VOLUMEs, so a forgotten mount fails loudly instead of creating an empty
# anonymous volume:
#   /workspace  the story's worktree, read-write. It is the app repository's root, so a
#               pack path such as src/domain/ resolves to /workspace/src/domain/
#   /pack       the pack snapshot, read-only
#   /bundle     the current task's bundle, read-only
#   /questions  the task's questions_dir(config.rpi_dir(...)), read-write; raise_question
#               writes question files here
#
# The spec server is launched by the agent as
#   /opt/factory/.venv/bin/python -m factory.spec.mcp_server --pack /pack --questions-dir /questions
# (factory.agents.builder_image.spec_server_config()). No DATABASE_URL or real model key
# is ever passed into this container (§8, §9).
#
# Everything under /opt/factory (venv, OpenHands SDK, factory code, hooks) is owned by root
# and read-only to the non-root `builder` user, so an agent cannot change its own runtime
# or guards (decision 0031).

FROM python:3.12.12-slim-trixie@sha256:f3fa41d74a768c2fce8016b98c191ae8c1bacd8f1152870a3f9f87d350920b7c

ARG NODE_MAJOR=24

# System tools: git for the worktree, tmux for the OpenHands terminal tool (it falls back
# to a plain subprocess terminal without it), ripgrep for the SDK's glob and grep tools
# (decision 0109: their Python fallback follows folder links, so a recursive glob near "/"
# loops through /proc for ever), and Node.js 24 LTS from NodeSource.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg git tmux ripgrep; \
    install -d -m 0755 /etc/apt/keyrings; \
    curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
        | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg; \
    echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" \
        > /etc/apt/sources.list.d/nodesource.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends nodejs; \
    apt-get purge -y --auto-remove gnupg; \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9.7@sha256:ba4857bf2a068e9bc0e64eed8563b065908a4cd6bfb66b531a9c424c8e25e142 /uv /uvx /usr/local/bin/

# The factory and its exact uv.lock dependencies (OpenHands SDK 1.62.0 among them), installed
# as root into /opt/factory/.venv with the image's own Python.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/factory/.venv \
    UV_NO_CACHE=1
WORKDIR /opt/factory
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ src/
RUN uv sync --frozen --no-dev --no-editable
COPY hooks/ hooks/
RUN chmod -R a+rX,go-w /opt/factory

# The app's test tools (decision 0076), in their own venv, apart from the factory's. They
# come first on PATH in sessions too (decision 0081), so the agent's `python`, `pytest`,
# `ruff`, and `mypy` are these; the factory's runtime, hooks, and spec server call
# /opt/factory/.venv/bin/python by its absolute path. Test runs set their own PATH.
# Pinned to the versions the factory's own dev dependencies lock.
RUN set -eux; \
    uv venv /opt/app-tools; \
    uv pip install --python /opt/app-tools/bin/python pytest==9.2.0 ruff==0.17.5 mypy==2.4.1; \
    chmod -R a+rX,go-w /opt/app-tools

ENV PATH=/opt/app-tools/bin:/opt/factory/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENHANDS_SUPPRESS_BANNER=1

# Non-root user; it owns only its home and the two read-write mount points.
RUN set -eux; \
    useradd --create-home --uid 10001 --user-group --shell /bin/bash builder; \
    install -d -m 0755 /pack /bundle; \
    install -d -m 0755 -o builder -g builder /workspace /questions

USER builder
WORKDIR /workspace

# One agent session (decision 0073): the request (with the short-lived proxy session key)
# arrives on stdin, never in the environment; the outcome is the single
# FACTORY-SESSION-OUTCOME line on stdout. BuilderContainerExecutor passes this command
# explicitly, with -i, --read-only, the four mounts, and --network builder-net.
CMD ["/opt/factory/.venv/bin/python", "-I", "-m", "factory.agents.container_executor"]
