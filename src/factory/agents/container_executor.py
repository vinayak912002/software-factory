"""Agent sessions inside the builder container (brief §7.7, §7.13, §7.17, §9; decision 0073).

Both ends of one session's protocol live here, so the wire format has one definition:

- **Host side.** :class:`BuilderContainerExecutor` is the orchestrator's
  :class:`~factory.agents.openhands_runner.SessionExecutor`. For each session it stages a
  ``/bundle`` folder (a copy of the task's bundle plus the session's guard policy), starts
  one ``docker run -i`` of the builder image with exactly the four mounts (story worktree at
  ``/workspace``, pack snapshot at ``/pack`` read-only, the staged bundle at ``/bundle``
  read-only, the task's questions folder at ``/questions``), writes the request to the
  container's stdin, waits up to the session timeout, reads the outcome from its stdout,
  and always removes the container.
- **Container side.** ``python -I -m factory.agents.container_executor`` (the image's
  ``CMD``) reads the request from stdin, runs it with
  :class:`~factory.agents.openhands_runner.InProcessExecutor` on ``/workspace`` with the
  role's tools (:func:`role_tools`), the five guard hooks, and the spec MCP server, and
  prints one ``FACTORY-SESSION-OUTCOME <json>`` line.

The request on stdin is the only way the session key enters the container: no ``-e``,
``--env``, or ``--env-file`` is ever passed, so the key is in no process environment and
not in ``docker inspect``. The host decides nothing the container can turn into a command:
the hooks and the MCP server are the container's own fixed ones, and the tools come from
the role.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factory.agents import builder_image
from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import CODE_ROLES, write_policy
from factory.agents.openhands_runner import (
    ExecutionOutcome,
    ExecutionRequest,
    InProcessExecutor,
    LlmSettings,
    SessionTimeoutError,
    build_llm,
)
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus
from factory.escalation.stop_codes import InfrastructureUnavailableError
from factory.observability.tracing import Scrubber

if TYPE_CHECKING:
    from openhands.sdk import LLM, Tool

#: The line the container prints its outcome on, and the one it prints a setup error on.
OUTCOME_MARKER = "FACTORY-SESSION-OUTCOME "
ERROR_MARKER = "FACTORY-SESSION-ERROR "
#: The command that serves one session inside the image (also the image's ``CMD``).
SESSION_COMMAND: tuple[str, ...] = (
    builder_image.PYTHON,
    "-I",
    "-m",
    "factory.agents.container_executor",
)
#: ``docker run`` exits 125 when Docker itself failed (no image, no network, bad flag).
DOCKER_FAILED_EXIT = 125
#: ``error_code`` of an outcome built on the host when the container gave none.
NO_OUTCOME_ERROR = "ContainerSessionError"
#: Longest stderr tail kept in an ``error_detail``.
MAX_DETAIL_CHARS = 2000
#: Docker's tmpfs default is ``noexec``; tools run helpers from HOME and /tmp (decision 0033).
_TMPFS = "rw,exec,nosuid"
#: Version of the stdin request format.
WIRE_VERSION: Literal[1] = 1


class ContainerStartError(InfrastructureUnavailableError):
    """Docker could not start the builder container (``STUCK-PERMISSION``, §7.10)."""


# --------------------------------------------------------------------------- wire format


class WireLlm(BaseModel):
    """The LLM settings as sent on stdin; ``api_key`` is the session key in clear."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    api_key: str = Field(min_length=1)
    effort: str = Field(min_length=1)
    usage_id: str = Field(min_length=1)


class WireRequest(BaseModel):
    """One session's request on the container's stdin.

    No hook config and no MCP config: inside the container they are always
    ``guards.guard_hook_config()`` and ``builder_image.spec_server_config()``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = WIRE_VERSION
    role: Role
    task_id: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    llm: WireLlm
    max_turns: int = Field(gt=0)
    max_budget_usd: float = Field(gt=0)
    #: ``<module>:<qualname>`` of the output schema, a class in the ``factory`` package.
    output_schema: str | None = None
    context_fraction: float = Field(gt=0, le=1)


def schema_ref(schema: type[BaseModel]) -> str:
    """``<module>:<qualname>`` of a role schema; it must be importable from ``factory``."""
    ref = f"{schema.__module__}:{schema.__qualname__}"
    if resolve_schema(ref) is not schema:
        raise ValueError(f"output schema {ref} is not an importable factory class")
    return ref


def resolve_schema(ref: str) -> type[BaseModel]:
    """The class named by :func:`schema_ref`; only classes under ``factory.`` load."""
    module_name, _, qualname = ref.partition(":")
    if not module_name.startswith("factory.") or not qualname:
        raise ValueError(f"output schema {ref!r} is not a factory class")
    found: Any = importlib.import_module(module_name)
    for part in qualname.split("."):
        found = getattr(found, part, None)
    if not (isinstance(found, type) and issubclass(found, BaseModel)):
        raise ValueError(f"output schema {ref!r} is not a pydantic model")
    return found


def to_wire(request: ExecutionRequest) -> bytes:
    """The request as the container reads it from stdin."""
    llm = request.llm
    wire = WireRequest(
        role=request.role,
        task_id=request.task_id,
        instruction=request.instruction,
        llm=WireLlm(
            model=llm.model,
            base_url=llm.base_url,
            api_key=llm.api_key.get_secret_value(),
            effort=llm.effort,
            usage_id=llm.usage_id,
        ),
        max_turns=request.max_turns,
        max_budget_usd=request.max_budget_usd,
        output_schema=schema_ref(request.output_schema) if request.output_schema else None,
        context_fraction=request.context_fraction,
    )
    return wire.model_dump_json().encode("utf-8")


def from_wire(data: bytes) -> ExecutionRequest:
    """The container's :class:`ExecutionRequest`, with its own guards and spec server."""
    from factory.agents.guards import guard_hook_config

    wire = WireRequest.model_validate_json(data)
    return ExecutionRequest(
        role=wire.role,
        task_id=wire.task_id,
        instruction=wire.instruction,
        llm=LlmSettings.model_validate(wire.llm.model_dump()),
        max_turns=wire.max_turns,
        max_budget_usd=wire.max_budget_usd,
        output_schema=resolve_schema(wire.output_schema) if wire.output_schema else None,
        mcp_config=builder_image.spec_server_config(),
        hook_config=guard_hook_config(),
        context_fraction=wire.context_fraction,
    )


def parse_outcome(stdout: str) -> ExecutionOutcome | None:
    """The outcome on the container's last ``FACTORY-SESSION-OUTCOME`` line, or ``None``."""
    for line in reversed(stdout.splitlines()):
        if line.startswith(OUTCOME_MARKER):
            try:
                return ExecutionOutcome.model_validate_json(line[len(OUTCOME_MARKER) :])
            except ValidationError:
                return None
    return None


def _error_line(stdout: str) -> str | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith(ERROR_MARKER):
            return line[len(ERROR_MARKER) :]
    return None


# --------------------------------------------------------------------------- role tools


def _tools(module: str, function: str) -> Callable[[], list[Tool]]:
    def load() -> list[Tool]:
        tools: list[Tool] = getattr(importlib.import_module(module), function)()
        return tools

    return load


#: Each builder role's tool specs. The test writer gets the implementer's tools and the test
#: reviewer the researcher's read-only ones (decision 0073); other roles have no session yet.
ROLE_TOOLS: dict[Role, Callable[[], list[Tool]]] = {
    Role.RESEARCHER: _tools("factory.rpi.research", "research_tools"),
    Role.PLANNER: _tools("factory.rpi.plan", "plan_tools"),
    Role.CRITIC: _tools("factory.rpi.critique", "critique_tools"),
    Role.IMPLEMENTER: _tools("factory.rpi.implement", "implement_tools"),
    Role.FIX: _tools("factory.agents.fixer", "fix_tools"),
    Role.CODE_REVIEWER: _tools("factory.agents.code_reviewer", "review_tools"),
    Role.DIAGNOSIS: _tools("factory.escalation.diagnosis", "read_only_tools"),
    Role.TEST_WRITER: _tools("factory.rpi.implement", "implement_tools"),
    Role.TEST_REVIEWER: _tools("factory.rpi.research", "research_tools"),
    Role.RELEASE_SUMMARIZER: _tools("factory.release.summary", "summary_tools"),
}


def role_tools(role: Role) -> list[Tool]:
    """The tools a session of ``role`` gets in the container."""
    load = ROLE_TOOLS.get(role)
    if load is None:
        raise ValueError(f"role {role.value!r} has no builder-container session")
    return load()


# --------------------------------------------------------------------------- container side


def serve(
    stdin: bytes,
    *,
    workspace: Path = Path(builder_image.WORKSPACE),
    policy_path: Path = Path(builder_image.GUARD_POLICY),
    llm_factory: Callable[[LlmSettings], LLM] = build_llm,
) -> ExecutionOutcome:
    """Run the session ``stdin`` describes, in this process (inside the container)."""
    if not policy_path.is_file():
        raise FileNotFoundError(f"no guard policy at {policy_path}; refusing to start")
    request = from_wire(stdin)
    executor = InProcessExecutor(
        request.llm.base_url, workspace, tools_for_role=role_tools, llm_factory=llm_factory
    )
    return executor.execute(request)


#: A container-side session server: the stdin request in, the outcome out.
Serve = Callable[..., ExecutionOutcome]


def main(
    *, llm_factory: Callable[[LlmSettings], LLM] = build_llm, serve_with: Serve = serve
) -> int:
    """The container's entrypoint: request on stdin, one outcome line on stdout.

    Everything else that writes to stdout (the SDK, tools, the MCP server's launcher) is
    sent to stderr, so the outcome line is the only thing on the real stdout. The
    verifier image passes its own ``serve_with`` (``factory.release.verifier.serve``).
    """
    out_fd = os.dup(1)
    os.dup2(2, 1)
    with os.fdopen(out_fd, "w", encoding="utf-8") as out:
        try:
            outcome = serve_with(sys.stdin.buffer.read(), llm_factory=llm_factory)
        except Exception as error:
            detail = {"error": type(error).__name__, "detail": str(error)[:MAX_DETAIL_CHARS]}
            out.write(ERROR_MARKER + json.dumps(detail) + "\n")
            return 1
        out.write(OUTCOME_MARKER + outcome.model_dump_json() + "\n")
        return 0


# --------------------------------------------------------------------------- host side


@dataclass(frozen=True)
class DockerResult:
    """What one ``docker run`` gave back; ``exit_code`` is ``None`` on timeout."""

    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False


class DockerCli(Protocol):
    """The two ``docker`` calls the executor makes; faked in unit tests."""

    def run(self, args: Sequence[str], stdin: bytes, timeout: float) -> DockerResult: ...

    def remove(self, name: str) -> None: ...


class SubprocessDocker:
    """The ``docker`` CLI on the local engine."""

    def run(self, args: Sequence[str], stdin: bytes, timeout: float) -> DockerResult:
        env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
        try:
            done = subprocess.run(
                list(args), input=stdin, capture_output=True, timeout=timeout, check=False, env=env
            )
        except subprocess.TimeoutExpired as exc:
            return DockerResult(None, _text(exc.stdout), _text(exc.stderr), timed_out=True)
        except FileNotFoundError as exc:
            raise ContainerStartError(f"docker is not available: {exc}") from exc
        return DockerResult(done.returncode, _text(done.stdout), _text(done.stderr))

    def remove(self, name: str) -> None:
        # Killing the CLI on a timeout leaves the container running; --rm covers normal exits.
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)


def _text(data: bytes | str | None) -> str:
    if data is None:
        return ""
    return data.decode("utf-8", "replace") if isinstance(data, bytes) else data


@dataclass(frozen=True)
class BindMount:
    """A bind mount: a host folder (``pathlib``) at a Linux path in the container."""

    source: Path
    target: str
    read_only: bool

    def arg(self) -> str:
        source = str(self.source.resolve())
        if "," in source or "=" in source:
            raise ValueError(f"cannot bind-mount {source}: ',' and '=' break --mount")
        arg = f"type=bind,source={source},target={self.target}"
        return arg + ",readonly" if self.read_only else arg


@dataclass(frozen=True)
class ContainerSession:
    """One staged session: the container's name, its mounts, and its log file."""

    name: str
    mounts: tuple[BindMount, ...]
    log_path: Path


#: The guard policy of one session, from its request (role, task, bundle).
PolicyFor = Callable[[ExecutionRequest], GuardPolicy]


@dataclass(frozen=True)
class ContainerUser:
    """The non-root user a session container runs as, and its tmpfs home."""

    uid: int
    gid: int
    home: str


BUILDER_USER = ContainerUser(builder_image.UID, builder_image.GID, builder_image.HOME)


def session_docker_args(
    session: ContainerSession,
    *,
    image: str,
    network: str,
    user: ContainerUser,
    workdir: str,
    command: Sequence[str],
) -> list[str]:
    """One session's ``docker run``: no environment, no socket, non-root, read-only."""
    args = [
        "docker",
        "run",
        "-i",
        "--rm",
        "--name",
        session.name,
        "--read-only",
        "--tmpfs",
        f"{builder_image.TMP}:{_TMPFS}",
        "--tmpfs",
        f"{user.home}:{_TMPFS},uid={user.uid},gid={user.gid},mode=0700",
        "--network",
        network,
        "--user",
        f"{user.uid}:{user.gid}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--workdir",
        workdir,
    ]
    for mount in session.mounts:
        args += ["--mount", mount.arg()]
    return [*args, image, *command]


def run_container_session(
    docker: DockerCli,
    session: ContainerSession,
    args: Sequence[str],
    request: ExecutionRequest,
    *,
    timeout_seconds: float,
    config: FactoryConfig,
) -> ExecutionOutcome:
    """Run one prepared session container and read its outcome (decision 0073).

    Always removes the container; writes its scrubbed stderr to ``session.log_path``.
    Raises :class:`SessionTimeoutError` on a timeout and :class:`ContainerStartError` when
    Docker could not start it; a container that gave no outcome is a ``failed`` one.
    """
    payload = to_wire(request)
    try:
        result = docker.run(args, payload, timeout_seconds)
    finally:
        docker.remove(session.name)
    scrubber = Scrubber.from_config(config).with_secrets(request.llm.api_key.get_secret_value())
    # Line by line: ``Scrubber.text`` shortens long values, which would cut the log.
    stderr = "".join(scrubber.text(line) for line in result.stderr.splitlines(keepends=True))
    session.log_path.parent.mkdir(parents=True, exist_ok=True)
    session.log_path.write_text(stderr, encoding="utf-8", newline="\n")
    if result.timed_out:
        raise SessionTimeoutError(
            f"session container {session.name} ran past {timeout_seconds:.0f}s; removed"
        )
    outcome = parse_outcome(result.stdout)
    if outcome is not None:
        return outcome
    if result.exit_code == DOCKER_FAILED_EXIT:
        raise ContainerStartError(
            f"docker could not start {session.name}: {stderr[-MAX_DETAIL_CHARS:].strip()}"
        )
    error = _error_line(result.stdout)
    detail = error if error is not None else stderr[-MAX_DETAIL_CHARS:].strip()
    return ExecutionOutcome(
        status=SessionStatus.FAILED,
        error_code=NO_OUTCOME_ERROR,
        error_detail=scrubber.text(
            f"container exited {result.exit_code} without an outcome: {detail}"
        ),
    )


#: Where each code role's bundle names the files the session may edit: the implementer's
#: approved plan (``BundleBuilder.implement``) and the fix round's pull-request files
#: (``fixer.fix_bundle``). The chain's after-session checks use the same lists
#: (``implement.out_of_plan``, ``fixer.outside_files``).
PLAN_FILES_KEYS: dict[Role, tuple[str, ...]] = {
    Role.IMPLEMENTER: ("approved_plan", "files"),
    Role.FIX: ("editable_files",),
}


def bundle_plan_files(role: Role, bundle: Mapping[str, Any]) -> tuple[str, ...]:
    """The files a code session may edit, as the orchestrator wrote them into its bundle.

    Raises :class:`ValueError` when the bundle names none, so the session never starts
    with a policy that makes nothing (or everything) editable.
    """
    path = PLAN_FILES_KEYS.get(role)
    if path is None:
        raise ValueError(f"role {role.value!r} edits no plan files")
    found: Any = bundle
    for key in path:
        found = found.get(key) if isinstance(found, Mapping) else None
    where = ".".join(path)
    if not isinstance(found, list) or not found:
        raise ValueError(f"the {role.value} bundle names no files at {where}")
    if not all(isinstance(f, str) and f for f in found):
        raise ValueError(f"the {role.value} bundle's {where} must be file paths")
    return tuple(found)


def plan_files_from_bundle(request: ExecutionRequest) -> tuple[str, ...]:
    """:func:`bundle_plan_files` of the request's bundle file on the host."""
    if request.bundle_path is None:
        raise ValueError(f"a {request.role.value} session needs its bundle on the host")
    bundle = json.loads(request.bundle_path.read_text(encoding="utf-8"))
    if not isinstance(bundle, dict):
        raise ValueError(f"bundle {request.bundle_path} is not a JSON object")
    return bundle_plan_files(request.role, bundle)


def story_policy_for(
    config: FactoryConfig,
    *,
    run_id: str,
    story_key: str,
    plan_files: Callable[[ExecutionRequest], Sequence[str]] = plan_files_from_bundle,
) -> PolicyFor:
    """``test_lock.story_policy`` per request.

    Implementer and fix sessions may edit only ``plan_files(request)`` (by default, the
    files their own bundle names), with tests locked and test runs blocked; any other
    result is refused.
    """
    from factory.checks.test_lock import story_policy

    def policy_for(request: ExecutionRequest) -> GuardPolicy:
        files: Sequence[str] = ()
        if request.role.value in CODE_ROLES:
            files = plan_files(request)
        policy = story_policy(
            config, request.role, run_id=run_id, story_key=story_key, plan_files=files
        )
        if request.role.value in CODE_ROLES and (
            set(policy.editable) != set(files)
            or not policy.tests_locked
            or not policy.block_test_runs
        ):
            raise ValueError(f"{request.role.value} policy does not match its plan's files")
        return policy

    return policy_for


class BuilderContainerExecutor:
    """Runs each session in a fresh builder container (decisions 0026, 0031, 0073).

    One executor serves one story: it knows the story's worktree and the run's pack
    snapshot. The questions folder is the task's (decision 0029).
    """

    def __init__(
        self,
        config: FactoryConfig,
        *,
        run_id: str,
        story_key: str,
        worktree: Path,
        pack_snapshot: Path,
        policy_for: PolicyFor,
        image: str | None = None,
        network: str = builder_image.NETWORK,
        timeout_seconds: float | None = None,
        docker: DockerCli | None = None,
        command: Sequence[str] = SESSION_COMMAND,
    ) -> None:
        self.config = config
        self.proxy_base_url = config.llm_proxy.url_for_containers
        self.run_id = run_id
        self.story_key = story_key
        self.worktree = worktree
        self.pack_snapshot = pack_snapshot
        self.policy_for = policy_for
        # Left out: factory.yaml builder.image (decision 0092; default factory-builder).
        self.image = image if image is not None else config.builder.image
        self.network = network
        ttl_seconds = config.llm_proxy.session_key_ttl_minutes * 60
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else ttl_seconds
        self.docker = docker or SubprocessDocker()
        self.command = tuple(command)

    def bundle_path_for_agent(self, bundle_path: Path) -> str:
        return f"{builder_image.BUNDLE}/{bundle_path.name}"

    # --- staging ------------------------------------------------------------------------

    def prepare(self, request: ExecutionRequest) -> ContainerSession:
        """Stage ``/bundle`` (bundle copy + guard policy) and the task's questions folder.

        A ``<bundle stem>.files/`` folder next to the bundle (a diagnosis's read-only
        evidence, decision 0143) is staged with it, so its relative paths resolve in
        ``/bundle``.
        """
        from factory.escalation.diagnosis import bundle_files_dir
        from factory.escalation.questions import questions_dir

        bundle = request.bundle_path
        if bundle is None or not bundle.is_file():
            raise ValueError(f"session needs its bundle file on the host, got {bundle}")
        if not self.worktree.is_dir() or not self.pack_snapshot.is_dir():
            raise ValueError("the story's worktree and the pack snapshot must exist")
        name = f"factory-session-{uuid.uuid4().hex[:12]}"
        stage = self.config.runs_dir(self.run_id) / "sessions" / name / "bundle"
        stage.mkdir(parents=True)
        shutil.copyfile(bundle, stage / bundle.name)
        files = bundle_files_dir(bundle)
        if files.is_dir():
            shutil.copytree(files, stage / files.name)
        write_policy(self.policy_for(request), stage / Path(builder_image.GUARD_POLICY).name)
        questions = questions_dir(self.config.rpi_dir(self.run_id, self.story_key, request.task_id))
        questions.mkdir(parents=True, exist_ok=True)
        mounts = (
            BindMount(self.worktree, builder_image.WORKSPACE, read_only=False),
            BindMount(self.pack_snapshot, builder_image.PACK, read_only=True),
            BindMount(stage, builder_image.BUNDLE, read_only=True),
            BindMount(questions, builder_image.QUESTIONS, read_only=False),
        )
        log_path = self.config.logs_dir(self.run_id) / "sessions" / f"{name}.log"
        return ContainerSession(name=name, mounts=mounts, log_path=log_path)

    def docker_args(self, session: ContainerSession) -> list[str]:
        """The ``docker run`` argument list: no environment, no socket, non-root, read-only."""
        return session_docker_args(
            session,
            image=self.image,
            network=self.network,
            user=BUILDER_USER,
            workdir=builder_image.WORKSPACE,
            command=self.command,
        )

    # --- SessionExecutor ----------------------------------------------------------------

    def execute(self, request: ExecutionRequest) -> ExecutionOutcome:
        session = self.prepare(request)
        return run_container_session(
            self.docker,
            session,
            self.docker_args(session),
            request,
            timeout_seconds=self.timeout_seconds,
            config=self.config,
        )


__all__ = [
    "BUILDER_USER",
    "DOCKER_FAILED_EXIT",
    "ERROR_MARKER",
    "NO_OUTCOME_ERROR",
    "OUTCOME_MARKER",
    "PLAN_FILES_KEYS",
    "ROLE_TOOLS",
    "SESSION_COMMAND",
    "BindMount",
    "BuilderContainerExecutor",
    "ContainerSession",
    "ContainerStartError",
    "ContainerUser",
    "DockerCli",
    "DockerResult",
    "PolicyFor",
    "Serve",
    "SubprocessDocker",
    "WireLlm",
    "WireRequest",
    "bundle_plan_files",
    "from_wire",
    "main",
    "parse_outcome",
    "plan_files_from_bundle",
    "resolve_schema",
    "role_tools",
    "run_container_session",
    "schema_ref",
    "serve",
    "session_docker_args",
    "story_policy_for",
    "to_wire",
]


if __name__ == "__main__":
    raise SystemExit(main())
