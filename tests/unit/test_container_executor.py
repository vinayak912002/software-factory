"""Unit tests for BuilderContainerExecutor and the container session protocol (decision 0073).

No container is started: a fake ``docker`` records the arguments and stdin and returns
scripted output. The real image is exercised by ``tests/integration/test_container_session.py``.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fake_proxy import ADMIN_KEY, Budget, FakeProxyState, fake_proxy, make_config
from pydantic import BaseModel, SecretStr

from factory.agents import builder_image
from factory.agents.container_executor import (
    DOCKER_FAILED_EXIT,
    ERROR_MARKER,
    NO_OUTCOME_ERROR,
    OUTCOME_MARKER,
    PLAN_FILES_KEYS,
    ROLE_TOOLS,
    BuilderContainerExecutor,
    ContainerStartError,
    DockerResult,
    WireRequest,
    bundle_plan_files,
    from_wire,
    parse_outcome,
    resolve_schema,
    role_tools,
    schema_ref,
    serve,
    story_policy_for,
    to_wire,
)
from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import policy_for_role
from factory.agents.openhands_runner import (
    ExecutionOutcome,
    ExecutionRequest,
    LlmSettings,
    OpenHandsAgentRunner,
    SessionTimeoutError,
)
from factory.agents.proxy_keys import ProxyAdminClient
from factory.agents.runner import STOP_TIMEOUT, ModelSpec
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.rpi.schemas import ResearchNote

#: No known credential shape, so only the explicit scrub of the session key can hide it.
KEY = "plain-session-value-0123456789"
RUN = "run1"
STORY = "S-1"
TASK = "T-7"


class FakeDocker:
    """Records every ``docker run`` and ``docker rm``; returns ``result`` or raises it."""

    def __init__(self, result: DockerResult | BaseException) -> None:
        self.result = result
        self.runs: list[tuple[list[str], bytes, float]] = []
        self.removed: list[str] = []

    def run(self, args: Sequence[str], stdin: bytes, timeout: float) -> DockerResult:
        self.runs.append((list(args), stdin, timeout))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result

    def remove(self, name: str) -> None:
        self.removed.append(name)


@pytest.fixture
def config(tmp_path: Path) -> FactoryConfig:
    base = make_config("http://localhost:4000")
    return base.model_copy(update={"workspace_root": tmp_path / "ws"})


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path, Path]:
    worktree = tmp_path / "worktree"
    pack = tmp_path / "pack-snapshot"
    bundle = tmp_path / "bundles" / f"{TASK}.research.json"
    (pack / "build-input").mkdir(parents=True)
    worktree.mkdir()
    bundle.parent.mkdir()
    bundle.write_text('{"task": "T-7"}\n', encoding="utf-8")
    return worktree, pack, bundle


def _outcome(**changes: Any) -> ExecutionOutcome:
    data: dict[str, Any] = {
        "status": SessionStatus.DONE,
        "structured_output": {"summary": "ok"},
        "llm_calls": 2,
        "priced_calls": 2,
        "sdk_cost_usd": 0.01,
        "tool_calls": [{"tool": "grep", "call_id": "c1", "status": "ok"}],
        "guard_blocks": [{"guard": "edit", "rule": "outside-plan", "reason": "no"}],
    }
    return ExecutionOutcome.model_validate({**data, **changes})


def _ok(outcome: ExecutionOutcome | None = None) -> DockerResult:
    line = OUTCOME_MARKER + (outcome or _outcome()).model_dump_json()
    return DockerResult(0, f"stray tool output\n{line}\n", "sdk log\n")


def _request(
    bundle: Path, role: Role = Role.RESEARCHER, schema: type[BaseModel] | None = None
) -> ExecutionRequest:
    return ExecutionRequest(
        role=role,
        task_id=TASK,
        instruction="Research the task.\nContext bundle: /bundle/T-7.research.json",
        llm=LlmSettings(
            model="litellm_proxy/claude-haiku-5-5",
            base_url="http://llm-proxy:4000",
            api_key=SecretStr(KEY),
            effort="medium",
            usage_id="factory/run1/T-7/researcher/1",
        ),
        max_turns=30,
        max_budget_usd=0.5,
        output_schema=schema,
        context_fraction=0.5,
        bundle_path=bundle,
    )


def _executor(
    config: FactoryConfig,
    dirs: tuple[Path, Path, Path],
    docker: FakeDocker,
    policy: GuardPolicy | None = None,
    **kw: Any,
) -> BuilderContainerExecutor:
    worktree, pack, _ = dirs
    chosen = policy or policy_for_role(config, Role.RESEARCHER)
    return BuilderContainerExecutor(
        config,
        run_id=RUN,
        story_key=STORY,
        worktree=worktree,
        pack_snapshot=pack,
        policy_for=lambda request: chosen,
        docker=docker,
        **kw,
    )


def _mounts(args: list[str]) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for flag, value in itertools.pairwise(args):
        if flag == "--mount":
            parts = {k: v for k, _, v in (p.partition("=") for p in value.split(","))}
            found[parts["target"]] = parts
    return found


def _flag(args: list[str], name: str) -> list[str]:
    return [value for flag, value in itertools.pairwise(args) if flag == name]


# --- docker run arguments ------------------------------------------------------------------


def test_mounts_exactly_the_worktree_pack_bundle_and_questions(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    worktree, pack, bundle = dirs
    docker = FakeDocker(_ok())
    _executor(config, dirs, docker).execute(_request(bundle))

    ((args, _, _),) = docker.runs
    mounts = _mounts(args)
    assert set(mounts) == {"/workspace", "/pack", "/bundle", "/questions"}
    assert mounts["/workspace"]["source"] == str(worktree.resolve())
    assert mounts["/pack"]["source"] == str(pack.resolve())
    questions = config.rpi_dir(RUN, STORY, TASK) / "questions"
    assert mounts["/questions"]["source"] == str(questions.resolve())
    assert questions.is_dir()
    assert all(m["type"] == "bind" for m in mounts.values())
    assert "readonly" in mounts["/pack"] and "readonly" in mounts["/bundle"]
    assert "readonly" not in mounts["/workspace"] and "readonly" not in mounts["/questions"]
    # No other way in: no -v, no volumes-from, no published ports.
    for flag in ("-v", "--volume", "--volumes-from", "-p", "--publish", "-P"):
        assert flag not in args


def test_the_bundle_mount_holds_only_this_tasks_bundle_and_its_guard_policy(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    _, _, bundle = dirs
    policy = policy_for_role(config, Role.IMPLEMENTER, plan_files=["src/app.py"])
    docker = FakeDocker(_ok())
    executor = _executor(config, dirs, docker, policy=policy)

    executor.execute(_request(bundle, role=Role.IMPLEMENTER))

    ((args, _, _),) = docker.runs
    staged = Path(_mounts(args)["/bundle"]["source"])
    assert sorted(p.name for p in staged.iterdir()) == ["T-7.research.json", "guard-policy.json"]
    assert (staged / bundle.name).read_bytes() == bundle.read_bytes()
    assert GuardPolicy.model_validate_json((staged / "guard-policy.json").read_text()) == policy
    assert executor.bundle_path_for_agent(bundle) == "/bundle/T-7.research.json"
    assert builder_image.GUARD_POLICY == "/bundle/guard-policy.json"


def test_runs_non_root_read_only_on_builder_net_without_the_docker_socket(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(_ok())
    _executor(config, dirs, docker).execute(_request(dirs[2]))

    ((args, _, _),) = docker.runs
    assert args[:3] == ["docker", "run", "-i"]
    assert _flag(args, "--user") == ["10001:10001"]
    assert _flag(args, "--network") == ["builder-net"]
    assert _flag(args, "--cap-drop") == ["ALL"]
    assert _flag(args, "--security-opt") == ["no-new-privileges"]
    assert "--read-only" in args and "--rm" in args
    assert "--privileged" not in args
    assert not any("docker.sock" in a for a in args)
    assert sorted(t.split(":")[0] for t in _flag(args, "--tmpfs")) == ["/home/builder", "/tmp"]
    image_at = args.index(builder_image.IMAGE)
    assert args[image_at + 1 :] == [
        builder_image.PYTHON,
        "-I",
        "-m",
        "factory.agents.container_executor",
    ]


def test_only_the_session_key_reaches_the_container_and_only_on_stdin(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(_ok())
    _executor(config, dirs, docker).execute(_request(dirs[2]))

    ((args, stdin, _),) = docker.runs
    for flag in ("-e", "--env", "--env-file"):
        assert flag not in args
    assert not any(KEY in a for a in args)
    wire = json.loads(stdin)
    assert set(wire) == set(WireRequest.model_fields)
    assert set(wire["llm"]) == {"model", "base_url", "api_key", "effort", "usage_id"}
    assert wire["llm"]["api_key"] == KEY
    assert wire["llm"]["base_url"] == "http://llm-proxy:4000"
    # Nothing else in the request looks like a credential.
    rest = {k: v for k, v in wire.items() if k != "llm"}
    assert "sk-" not in json.dumps(rest)
    assert ADMIN_KEY not in stdin.decode()
    assert config.env.database_url.get_secret_value() not in stdin.decode()


# --- outcome -----------------------------------------------------------------------------


def test_reads_the_outcome_line_and_keeps_tool_calls_and_guard_blocks(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    expected = _outcome()
    docker = FakeDocker(_ok(expected))
    outcome = _executor(config, dirs, docker).execute(_request(dirs[2]))

    assert outcome == expected
    assert outcome.tool_calls[0]["tool"] == "grep"
    assert outcome.guard_blocks[0]["guard"] == "edit"


def test_the_last_outcome_line_wins_and_a_bad_line_is_no_outcome() -> None:
    first = OUTCOME_MARKER + _outcome(llm_calls=1, priced_calls=1).model_dump_json()
    last = OUTCOME_MARKER + _outcome(llm_calls=5, priced_calls=5).model_dump_json()
    parsed = parse_outcome(f"{first}\nnoise\n{last}\n")
    assert parsed is not None and parsed.llm_calls == 5
    assert parse_outcome(OUTCOME_MARKER + '{"status": "bogus"}') is None
    assert parse_outcome("no marker here") is None


def test_a_container_without_an_outcome_is_a_failed_session_with_the_key_scrubbed(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    error = ERROR_MARKER + json.dumps({"error": "RuntimeError", "detail": f"bad key {KEY}"})
    docker = FakeDocker(DockerResult(1, error + "\n", f"Traceback ... {KEY}\n"))
    outcome = _executor(config, dirs, docker).execute(_request(dirs[2]))

    assert outcome.status == SessionStatus.FAILED
    assert outcome.error_code == NO_OUTCOME_ERROR
    assert outcome.error_detail is not None
    assert "RuntimeError" in outcome.error_detail and KEY not in outcome.error_detail
    (log,) = (config.logs_dir(RUN) / "sessions").iterdir()
    assert "Traceback" in log.read_text() and KEY not in log.read_text()


def test_docker_failing_to_start_the_container_is_stuck_permission(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(DockerResult(DOCKER_FAILED_EXIT, "", "network builder-net not found"))
    with pytest.raises(ContainerStartError, match="builder-net") as caught:
        _executor(config, dirs, docker).execute(_request(dirs[2]))
    assert caught.value.stop_code == StopCode.PERMISSION
    assert len(docker.removed) == 1


# --- timeout and cleanup ------------------------------------------------------------------


def test_a_hung_session_is_stopped_at_its_timeout_and_removed(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(DockerResult(None, "", "", timed_out=True))
    executor = _executor(config, dirs, docker, timeout_seconds=7)

    with pytest.raises(SessionTimeoutError, match="7s"):
        executor.execute(_request(dirs[2]))

    ((args, _, timeout),) = docker.runs
    assert timeout == 7
    assert docker.removed == [_flag(args, "--name")[0]]


def test_the_default_timeout_is_the_session_key_ttl(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    executor = _executor(config, dirs, FakeDocker(_ok()))
    assert executor.timeout_seconds == config.llm_proxy.session_key_ttl_minutes * 60


@pytest.mark.parametrize("result", [_ok(), RuntimeError("docker CLI crashed")])
def test_the_container_is_always_removed(
    config: FactoryConfig, dirs: tuple[Path, Path, Path], result: Any
) -> None:
    docker = FakeDocker(result)
    executor = _executor(config, dirs, docker)
    if isinstance(result, BaseException):
        with pytest.raises(RuntimeError):
            executor.execute(_request(dirs[2]))
    else:
        executor.execute(_request(dirs[2]))
    ((args, _, _),) = docker.runs
    assert docker.removed == [_flag(args, "--name")[0]]


def test_each_session_gets_its_own_container_and_staging(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(_ok())
    executor = _executor(config, dirs, docker)
    executor.execute(_request(dirs[2]))
    executor.execute(_request(dirs[2]))
    names = [_flag(args, "--name")[0] for args, _, _ in docker.runs]
    stages = [_mounts(args)["/bundle"]["source"] for args, _, _ in docker.runs]
    assert len(set(names)) == 2 and len(set(stages)) == 2


def test_a_bundles_files_folder_is_staged_inside_bundle(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    """Decision 0143: a diagnosis's read-only copies resolve under ``/bundle``."""
    bundle = dirs[2]
    files = bundle.with_name(bundle.stem + ".files")
    (files / "logs").mkdir(parents=True)
    (files / "logs" / "T.log").write_text("boom\n", encoding="utf-8")
    docker = FakeDocker(_ok())
    _executor(config, dirs, docker).execute(_request(bundle))
    ((args, _, _),) = docker.runs
    stage = Path(_mounts(args)["/bundle"]["source"])
    assert (stage / files.name / "logs" / "T.log").read_text(encoding="utf-8") == "boom\n"


def test_a_request_without_its_bundle_file_is_refused(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    docker = FakeDocker(_ok())
    request = _request(dirs[2]).model_copy(update={"bundle_path": dirs[2].with_name("gone.json")})
    with pytest.raises(ValueError, match="bundle"):
        _executor(config, dirs, docker).execute(request)
    assert docker.runs == []


@pytest.fixture
def proxy() -> Iterator[tuple[str, FakeProxyState]]:
    with fake_proxy() as served:
        yield served


def test_the_runner_reports_an_executor_timeout_as_a_stopped_session(
    proxy: tuple[str, FakeProxyState], tmp_path: Path, dirs: tuple[Path, Path, Path]
) -> None:
    url, state = proxy
    config = make_config(url).model_copy(update={"workspace_root": tmp_path / "ws"})
    prompts = tmp_path / "prompts"
    prompts.mkdir()
    (prompts / "researcher.md").write_text("You are the researcher.\n", encoding="utf-8")
    docker = FakeDocker(DockerResult(None, "", "", timed_out=True))
    runner = OpenHandsAgentRunner(
        config,
        RUN,
        ProxyAdminClient(url, SecretStr(ADMIN_KEY), attempts=1, sleep=lambda _: None),
        _executor(config, dirs, docker, timeout_seconds=5),
        Budget(task=1.0, run=10.0),
        prompts_dir=prompts,
    )
    result = runner.run_session(
        Role.RESEARCHER, dirs[2], TASK, ModelSpec.for_role(config, Role.RESEARCHER), None
    )
    assert result.status == SessionStatus.STOPPED
    assert result.stop_reason == STOP_TIMEOUT
    assert len(docker.removed) == 1
    assert any(r.path == "/key/delete" for r in state.requests)


# --- wire format -------------------------------------------------------------------------


def test_the_wire_request_round_trips_with_the_containers_own_guards_and_spec_server(
    dirs: tuple[Path, Path, Path],
) -> None:
    request = _request(dirs[2], schema=ResearchNote)
    back = from_wire(to_wire(request))

    assert back.role == request.role and back.task_id == TASK
    assert back.instruction == request.instruction
    assert back.llm == request.llm
    assert back.output_schema is ResearchNote
    assert back.max_turns == 30 and back.max_budget_usd == 0.5 and back.context_fraction == 0.5
    assert back.mcp_config == builder_image.spec_server_config()
    names = [m.hooks[0].name for m in back.hook_config.pre_tool_use]
    assert sorted(names) == [
        f"guard_{g}" for g in ("edit", "network", "package", "secrets", "tests_run")
    ]
    assert back.bundle_path is None


def test_schema_refs_load_only_factory_classes() -> None:
    assert schema_ref(ResearchNote) == "factory.rpi.schemas:ResearchNote"
    assert resolve_schema("factory.rpi.schemas:ResearchNote") is ResearchNote
    for bad in ("os:system", "pydantic:BaseModel", "factory.rpi.schemas:Nope", "factory.config"):
        with pytest.raises(ValueError):
            resolve_schema(bad)

    class Local(BaseModel):
        x: int

    with pytest.raises(ValueError, match="not a factory class"):
        schema_ref(Local)


def test_unknown_wire_fields_are_refused(dirs: tuple[Path, Path, Path]) -> None:
    wire = json.loads(to_wire(_request(dirs[2])))
    wire["hook_config"] = {"pre_tool_use": []}
    with pytest.raises(ValueError, match="hook_config"):
        from_wire(json.dumps(wire).encode())


# --- container side ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "names"),
    [
        (Role.RESEARCHER, {"read_file", "list_directory", "glob", "grep"}),
        (Role.PLANNER, {"read_file", "list_directory", "glob", "grep"}),
        (Role.CRITIC, {"read_file", "list_directory", "glob", "grep"}),
        (Role.TEST_REVIEWER, {"read_file", "list_directory", "glob", "grep"}),
        (Role.CODE_REVIEWER, {"read_file", "list_directory", "glob", "grep"}),
        (Role.DIAGNOSIS, {"read_file", "list_directory", "glob", "grep"}),
        (Role.IMPLEMENTER, {"terminal", "file_editor", "glob", "grep"}),
        (Role.FIX, {"terminal", "file_editor", "glob", "grep"}),
        (Role.TEST_WRITER, {"terminal", "file_editor", "glob", "grep"}),
    ],
)
def test_role_tools(role: Role, names: set[str]) -> None:
    assert {tool.name for tool in role_tools(role)} == names


def test_roles_without_a_builder_session_are_refused() -> None:
    assert Role.RETRO not in ROLE_TOOLS
    with pytest.raises(ValueError, match="retro"):
        role_tools(Role.RETRO)


def test_serve_refuses_to_start_without_a_guard_policy(
    tmp_path: Path, dirs: tuple[Path, Path, Path]
) -> None:
    with pytest.raises(FileNotFoundError, match="guard policy"):
        serve(to_wire(_request(dirs[2])), workspace=tmp_path, policy_path=tmp_path / "none.json")


# --- policies ------------------------------------------------------------------------------


def _bundle_at(path: Path, bundle: dict[str, Any]) -> Path:
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return path


def test_the_implementers_policy_edits_the_approved_plans_files_from_its_bundle(
    config: FactoryConfig, tmp_path: Path
) -> None:
    bundle = _bundle_at(
        tmp_path / "T-7.implement.json",
        {"approved_plan": {"files": ["src/app.py", "src/util.py"]}, "editable_files": ["x"]},
    )
    policy = story_policy_for(config, run_id=RUN, story_key=STORY)(
        _request(bundle, role=Role.IMPLEMENTER)
    )
    assert sorted(policy.editable) == ["src/app.py", "src/util.py"]
    assert policy.tests_locked and policy.block_test_runs


def test_the_fix_policy_edits_the_bundles_pull_request_files(
    config: FactoryConfig, tmp_path: Path
) -> None:
    bundle = _bundle_at(
        tmp_path / "S-1.fix-1.json",
        {"editable_files": ["src/convert.py"], "approved_plan": {"files": ["x"]}},
    )
    policy = story_policy_for(config, run_id=RUN, story_key=STORY)(_request(bundle, role=Role.FIX))
    assert policy.editable == ("src/convert.py",)
    assert policy.tests_locked and policy.block_test_runs


@pytest.mark.parametrize(
    ("role", "bundle", "problem"),
    [
        (Role.IMPLEMENTER, {}, "no files at approved_plan.files"),
        (Role.IMPLEMENTER, {"approved_plan": {"files": []}}, "no files"),
        (Role.IMPLEMENTER, {"approved_plan": ["src/app.py"]}, "no files"),
        (Role.IMPLEMENTER, {"approved_plan": {"files": ["ok.py", 3]}}, "must be file paths"),
        (Role.FIX, {"approved_plan": {"files": ["src/app.py"]}}, "no files at editable_files"),
        (Role.FIX, {"editable_files": [""]}, "must be file paths"),
    ],
)
def test_a_code_session_whose_bundle_names_no_files_is_refused(
    config: FactoryConfig, tmp_path: Path, role: Role, bundle: dict[str, Any], problem: str
) -> None:
    docker = FakeDocker(_ok())
    path = _bundle_at(tmp_path / "b.json", bundle)
    worktree, pack = tmp_path / "wt", tmp_path / "pack"
    worktree.mkdir()
    pack.mkdir()
    executor = BuilderContainerExecutor(
        config,
        run_id=RUN,
        story_key=STORY,
        worktree=worktree,
        pack_snapshot=pack,
        policy_for=story_policy_for(config, run_id=RUN, story_key=STORY),
        docker=docker,
    )
    with pytest.raises(ValueError, match=problem):
        executor.execute(_request(path, role=role))
    assert docker.runs == []


def test_read_only_roles_get_no_editable_files_whatever_their_bundle_says(
    config: FactoryConfig, tmp_path: Path
) -> None:
    bundle = _bundle_at(tmp_path / "T-7.research.json", {"approved_plan": {"files": ["a.py"]}})
    policy = story_policy_for(config, run_id=RUN, story_key=STORY)(_request(bundle))
    assert policy.editable == ()
    with pytest.raises(ValueError, match="edits no plan files"):
        bundle_plan_files(Role.RESEARCHER, {"approved_plan": {"files": ["a.py"]}})


def test_a_custom_plan_files_source_replaces_the_bundle(
    config: FactoryConfig, dirs: tuple[Path, Path, Path]
) -> None:
    custom = story_policy_for(
        config, run_id=RUN, story_key=STORY, plan_files=lambda request: ["src/app.py"]
    )
    assert custom(_request(dirs[2], role=Role.IMPLEMENTER)).editable == ("src/app.py",)
    assert PLAN_FILES_KEYS == {
        Role.IMPLEMENTER: ("approved_plan", "files"),
        Role.FIX: ("editable_files",),
    }
