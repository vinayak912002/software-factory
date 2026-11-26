"""The isolated verifier: the holdout test writer (brief §7.6, §7.9, §7.13; decision 0087).

The hidden scenarios (``holdout/``) are read in one place only: a verifier container
that mounts the run's holdout snapshot and the run's ``verifier/`` folder, and never a
worktree. There the holdout test writer turns the scenarios into executable tests, and
the orchestrator writes the HS-to-AC map from the writer's report.

Host side, :func:`run_holdout_writer`:

1. reads the HS IDs (and, to check for leaks, the scenario text) from
   ``<workspace_root>/holdout/<pack-sha>/hidden-scenarios.md``, made by
   :func:`factory.graph.worktree.snapshot_holdout`;
2. stages the API contract, :func:`stage_api_contract`: the ``verifier.api_contract``
   files and sections of the pack snapshot, plus ``acceptance-criteria.json`` (every AC
   ID and its exact text), in ``verifier/<run-id>/api-contract/``;
3. runs one :data:`Role.HOLDOUT_TEST_WRITER` session through the given runner (in the
   verifier container, :class:`VerifierContainerExecutor`), with a bundle that names
   IDs and paths only, never scenario text;
4. checks the report and the test files, :func:`check_holdout_tests`, including that no
   test file repeats :data:`LEAK_WORDS` words in a row of any scenario's text; a failed
   check runs a fresh session, up to ``limits.attempts_per_check``;
5. writes ``verifier/<run-id>/hs_to_ac_map.json`` (IDs only) and ``writer/result.json``.

The session saves **no handoff record** (decision 0038): a record would reach later
builder bundles. Its cost goes to ``on_cost`` as a run-level ``costs`` row. Its files and
its container log stay under ``verifier/<run-id>/``, never under ``runs/<run-id>/``,
whose logs other sessions may read.

Container side, :func:`serve` (the verifier image's ``CMD``,
``python -I -m factory.release.verifier``): only the holdout writer's role is served,
with :func:`holdout_tools` (no terminal), the verifier guard on every tool
(:func:`factory.agents.verifier_guard.verifier_hook_config`), and no MCP server.
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from factory.agents import verifier_image
from factory.agents.container_executor import (
    BindMount,
    ContainerSession,
    ContainerUser,
    DockerCli,
    SubprocessDocker,
    from_wire,
    main,
    run_container_session,
    session_docker_args,
)
from factory.agents.openhands_runner import (
    ExecutionOutcome,
    ExecutionRequest,
    InProcessExecutor,
    LlmSettings,
    build_llm,
)
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.agents.verifier_guard import (
    HOLDOUT_TOOLS,
    VerifierPolicy,
    holdout_policy,
    load_policy,
    verifier_hook_config,
    write_policy,
)
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus, StopCode
from factory.escalation.stop_codes import StopSignal, from_guard_blocks
from factory.spec.index import SpecIndex, build_spec_index

if TYPE_CHECKING:
    from openhands.sdk import LLM, Tool

    from factory.checks.limits import CostEntry

#: The runner's ``task_id`` for the writer: one session per run, over every scenario.
HOLDOUT_TASK = "HOLDOUT"
ROLE = Role.HOLDOUT_TEST_WRITER
#: The pack's hidden-scenario file, inside ``holdout/``.
SCENARIOS_FILE = "hidden-scenarios.md"
#: The AC index staged into the API contract.
AC_INDEX_FILE = "acceptance-criteria.json"
MAP_FILE = "hs_to_ac_map.json"
MAP_FORMAT = "factory-hs-ac-map/1"
BUNDLE_VERSION = 1
#: A test file that repeats this many words in a row of a scenario's text exposes it.
LEAK_WORDS = 6
#: The environment variable the holdout tests read the staging address from (E4-S2-T2
#: sets it when it runs them).
STAGING_ENV = "STAGING_URL"
#: Events (``on_event`` kinds).
WRITTEN_EVENT = "holdout_tests_written"
FAILED_EVENT = "holdout_tests_failed"
#: The command the verifier image serves one session with (also its ``CMD``).
VERIFIER_COMMAND: tuple[str, ...] = (verifier_image.PYTHON, "-I", "-m", "factory.release.verifier")
VERIFIER_USER = ContainerUser(verifier_image.UID, verifier_image.GID, verifier_image.HOME)
#: Container paths a verifier session must never have: the builder's mounts (§7.13).
BUILDER_TARGETS = frozenset({"/workspace", "/pack", "/questions"})

_HS_ROW = re.compile(r"^\|\s*(?:\*\*)?(HS-\d+)(?:\*\*)?\s*\|(.*)$")
_WORD = re.compile(r"[a-z0-9]+")

EventSink = Callable[[str, str, dict[str, Any]], None]
CostSink = Callable[["CostEntry"], None]


class HoldoutError(ValueError):
    """The holdout writer cannot start: a snapshot, the contract, or a path is missing."""


# --------------------------------------------------------------------------- paths


def api_contract_dir(config: FactoryConfig, run_id: str) -> Path:
    return config.verifier_dir(run_id) / "api-contract"


def holdout_tests_dir(config: FactoryConfig, run_id: str) -> Path:
    return config.verifier_dir(run_id) / "tests"


def writer_dir(config: FactoryConfig, run_id: str) -> Path:
    """The writer's bundles, session files, staged ``/bundle`` folders, and result."""
    return config.verifier_dir(run_id) / "writer"


def map_path(config: FactoryConfig, run_id: str) -> Path:
    return config.verifier_dir(run_id) / MAP_FILE


# --------------------------------------------------------------------------- scenarios


def read_scenarios(path: Path) -> dict[str, str]:
    """HS ID → the rest of its table row (the scenario's text), in file order."""
    scenarios: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _HS_ROW.match(line.strip())
        if match:
            hs_id, rest = match.groups()
            if hs_id in scenarios:
                raise HoldoutError(f"{path.name}: {hs_id} is defined twice")
            scenarios[hs_id] = " ".join(c.strip() for c in rest.split("|") if c.strip())
    if not scenarios:
        raise HoldoutError(f"{path.name} defines no hidden scenarios")
    return scenarios


def name_part(hs_id: str) -> str:
    """The text a scenario's test names must contain: ``HS-01`` → ``hs_01``."""
    return hs_id.lower().replace("-", "_")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def leaked_scenarios(text: str, scenarios: Mapping[str, str], words: int = LEAK_WORDS) -> list[str]:
    """HS IDs whose text ``text`` repeats ``words`` or more words in a row of."""
    found = _words(text)
    have = {tuple(found[i : i + words]) for i in range(len(found) - words + 1)}
    leaked = []
    for hs_id, scenario in scenarios.items():
        own = _words(scenario)
        if any(tuple(own[i : i + words]) in have for i in range(len(own) - words + 1)):
            leaked.append(hs_id)
    return leaked


# --------------------------------------------------------------------------- API contract


def acceptance_criteria(index: SpecIndex) -> list[dict[str, str]]:
    """Every AC of the pack, ``{id, text}``, in ID order."""
    return [
        {"id": ident, "text": index.get_by_id(ident).text}
        for ident in index.all_ids()
        if ident.startswith("AC-")
    ]


def stage_api_contract(
    config: FactoryConfig, run_id: str, pack_snapshot: Path, index: SpecIndex
) -> Path:
    """Write the run's API contract to ``verifier/<run-id>/api-contract/``; return it.

    Each ``verifier.api_contract`` entry's exact text: a whole file, or one section of it
    (sections of the same file go into that file, in config order). Plus
    :data:`AC_INDEX_FILE`. The folder is rewritten each time; its content depends only on
    the config and the pack snapshot.
    """
    target = api_contract_dir(config, run_id)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    build_input = pack_snapshot / "build-input"
    texts: dict[str, list[str]] = {}
    for file, heading in config.verifier.entries():
        if heading is None:
            source = build_input / file
            if not source.is_file():
                raise HoldoutError(f"verifier.api_contract: no file {file} in the pack")
            text = source.read_text(encoding="utf-8")
        else:
            try:
                text = index.get_section(file, heading)
            except LookupError as error:
                raise HoldoutError(f"verifier.api_contract: {error}") from error
        texts.setdefault(file, []).append(text.rstrip("\n") + "\n")
    for file, parts in texts.items():
        dest = target / file
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    _write_json(target / AC_INDEX_FILE, {"acceptance_criteria": acceptance_criteria(index)})
    return target


def contract_files(contract: Path) -> list[str]:
    """The API contract's files as the writer sees them, ``/api-contract/...``."""
    return [
        f"{verifier_image.API_CONTRACT}/{path.relative_to(contract).as_posix()}"
        for path in sorted(contract.rglob("*"))
        if path.is_file()
    ]


# --------------------------------------------------------------------------- report


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class HoldoutTest(_Model):
    """One test: its file, relative to ``/verifier/tests``, and its function name."""

    file: str = Field(min_length=1)
    name: str = Field(pattern=r"^test_[A-Za-z0-9_]+$")


class ScenarioTests(_Model):
    """One scenario's ACs and the tests that check it."""

    hs_id: str = Field(pattern=r"^HS-\d+$")
    ac_ids: list[str] = Field(min_length=1)
    tests: list[HoldoutTest] = Field(min_length=1)


class HoldoutTestReport(_Model):
    """The writer's ``finish`` output: one entry per hidden scenario, IDs and names only."""

    scenarios: list[ScenarioTests] = Field(min_length=1)


@dataclass(frozen=True)
class HoldoutCheck:
    report: HoldoutTestReport | None
    problems: list[str]


def _test_file_problem(file: str) -> str | None:
    parts = PurePosixPath(file).parts
    if (
        "\\" in file
        or file.startswith("/")
        or any(p in {"", ".", ".."} for p in parts)
        or not parts[-1].startswith("test_")
        or not file.endswith(".py")
    ):
        return f"test file {file!r} must be a test_*.py path relative to the tests folder"
    return None


def check_holdout_tests(
    output: Mapping[str, Any] | None,
    *,
    scenarios: Mapping[str, str],
    ac_ids: Sequence[str],
    tests: Path,
) -> HoldoutCheck:
    """Check the writer's report against the scenarios, the ACs, and the files in ``tests``.

    Problems name IDs, files, and test names only, never scenario text, because they go
    back into the next session's bundle.
    """
    if output is None:
        return HoldoutCheck(None, ["the session returned no report"])
    try:
        report = HoldoutTestReport.model_validate(output)
    except ValidationError as error:
        return HoldoutCheck(
            None, [f"report does not match the schema: {error.error_count()} error(s)"]
        )
    problems: list[str] = []
    seen = [s.hs_id for s in report.scenarios]
    for hs_id in sorted({h for h in seen if seen.count(h) > 1}):
        problems.append(f"{hs_id} is reported more than once")
    for hs_id in sorted(set(seen) - set(scenarios)):
        problems.append(f"{hs_id} is not a hidden scenario")
    for hs_id in [h for h in scenarios if h not in seen]:
        problems.append(f"{hs_id} has no tests")
    known = set(ac_ids)
    texts: dict[str, str] = {}
    for scenario in report.scenarios:
        for ac in scenario.ac_ids:
            if ac not in known:
                problems.append(f"{scenario.hs_id}: {ac} is not an acceptance criterion")
        for test in scenario.tests:
            bad = _test_file_problem(test.file)
            if bad:
                problems.append(f"{scenario.hs_id}: {bad}")
                continue
            path = tests / test.file
            if not path.is_file():
                problems.append(f"{scenario.hs_id}: test file {test.file} does not exist")
                continue
            text = texts.setdefault(test.file, path.read_text(encoding="utf-8", errors="replace"))
            if name_part(scenario.hs_id) not in test.name:
                problems.append(
                    f"{scenario.hs_id}: test {test.name} must contain "
                    f"{name_part(scenario.hs_id)!r} in its name"
                )
            if not re.search(rf"^\s*(async\s+)?def\s+{re.escape(test.name)}\s*\(", text, re.M):
                problems.append(f"{scenario.hs_id}: {test.file} defines no test {test.name}")
    for path in sorted(p for p in tests.rglob("*") if p.is_file()):
        rel = path.relative_to(tests).as_posix()
        if "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel} is not UTF-8 text")
            continue
        for hs_id in leaked_scenarios(text, scenarios):
            problems.append(
                f"{rel} repeats {LEAK_WORDS} or more words in a row from the text of {hs_id}; "
                "tests must not expose scenario text"
            )
    return HoldoutCheck(report, problems)


def hs_to_ac_map(report: HoldoutTestReport, *, run_id: str, pack_sha: str) -> dict[str, Any]:
    """The HS-to-AC map (IDs, files, and test names only), in report order."""
    return {
        "format": MAP_FORMAT,
        "run_id": run_id,
        "pack_sha": pack_sha,
        "scenarios": {
            s.hs_id: {
                "acs": list(s.ac_ids),
                "tests": [{"file": t.file, "name": t.name} for t in s.tests],
            }
            for s in report.scenarios
        },
    }


# --------------------------------------------------------------------------- the writer


@dataclass(frozen=True)
class HoldoutTests:
    """What :func:`run_holdout_writer` gave: ``ok``, ``failed`` (retries used up), or
    ``stopped`` (a guard blocked a call). ``stop`` is the escalation for the caller."""

    status: Literal["ok", "failed", "stopped"]
    sessions: int
    map_path: Path | None = None
    problems: list[str] = field(default_factory=list)
    stop: StopSignal | None = None

    def to_json(self) -> dict[str, Any]:
        stop = None
        if self.stop is not None:
            stop = {
                "code": self.stop.code.value,
                "reason": self.stop.reason,
                "detector": self.stop.detector,
                "details": dict(self.stop.details),
            }
        return {
            "status": self.status,
            "sessions": self.sessions,
            "map_path": str(self.map_path) if self.map_path else None,
            "problems": list(self.problems),
            "stop": stop,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> HoldoutTests:
        stop = data.get("stop")
        return cls(
            status=data["status"],
            sessions=int(data["sessions"]),
            map_path=Path(data["map_path"]) if data.get("map_path") else None,
            problems=[str(p) for p in data.get("problems", [])],
            stop=StopSignal(
                StopCode(stop["code"]), stop["reason"], stop["detector"], stop.get("details", {})
            )
            if stop
            else None,
        )


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    temp.replace(path)


def holdout_bundle(
    *,
    run_id: str,
    scenario_ids: Sequence[str],
    contract: Sequence[str],
    attempt: int,
    problems: Sequence[str] = (),
) -> dict[str, Any]:
    """The writer's bundle: IDs and container paths only, never scenario text."""
    bundle: dict[str, Any] = {
        "version": BUNDLE_VERSION,
        "role": ROLE.value,
        "run_id": run_id,
        "attempt": attempt,
        "scenarios": {
            "file": f"{verifier_image.HOLDOUT}/{SCENARIOS_FILE}",
            "ids": list(scenario_ids),
            "name_contains": {hs_id: name_part(hs_id) for hs_id in scenario_ids},
        },
        "api_contract": {
            "folder": verifier_image.API_CONTRACT,
            "files": list(contract),
            "acceptance_criteria": f"{verifier_image.API_CONTRACT}/{AC_INDEX_FILE}",
        },
        "tests_dir": verifier_image.TESTS,
        "framework": "pytest",
        "staging_env": STAGING_ENV,
    }
    if problems:
        bundle["revision"] = {"attempt": attempt - 1, "problems": list(problems)}
    return bundle


def _reset(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)


def run_holdout_writer(
    run_id: str,
    pack_sha: str,
    config: FactoryConfig,
    *,
    runner: AgentRunner,
    index: SpecIndex | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
) -> HoldoutTests:
    """Write the run's holdout tests and HS-to-AC map, or say why not (see module doc).

    A saved ``writer/result.json`` is returned as it is, with no session. Sessions
    already saved by an interrupted run count toward ``limits.attempts_per_check``. No
    handoff record is saved (decision 0038).
    """
    emit = on_event or (lambda _kind, _message, _data: None)
    work = writer_dir(config, run_id)
    result_path = work / "result.json"
    if result_path.is_file():
        return HoldoutTests.from_json(json.loads(result_path.read_text(encoding="utf-8")))

    holdout = config.holdout_snapshot_dir(pack_sha)
    scenarios_path = holdout / SCENARIOS_FILE
    if not scenarios_path.is_file():
        raise HoldoutError(f"no holdout snapshot at {holdout}; run snapshot_holdout first")
    pack_snapshot = config.pack_snapshot_dir(pack_sha)
    if not (pack_snapshot / "build-input").is_dir():
        raise HoldoutError(f"no pack snapshot at {pack_snapshot}")
    scenarios = read_scenarios(scenarios_path)
    index = index if index is not None else build_spec_index(pack_snapshot)
    contract = stage_api_contract(config, run_id, pack_snapshot, index)
    ac_ids = [ac["id"] for ac in acceptance_criteria(index)]
    model = ModelSpec.for_role(config, ROLE)
    tests = holdout_tests_dir(config, run_id)
    limit = config.limits.attempts_per_check

    sessions = sorted(work.glob("session-*.json"))
    problems: list[str] = []
    if sessions:
        problems = list(json.loads(sessions[-1].read_text(encoding="utf-8"))["problems"])
    number = len(sessions)
    outcome: HoldoutTests | None = None
    while number < limit:
        number += 1
        _reset(tests)
        bundle = work / f"bundle-{number}.json"
        _write_json(
            bundle,
            holdout_bundle(
                run_id=run_id,
                scenario_ids=list(scenarios),
                contract=contract_files(contract),
                attempt=number,
                problems=problems,
            ),
        )
        result = runner.run_session(ROLE, bundle, HOLDOUT_TASK, model, HoldoutTestReport)
        if on_cost is not None:
            _record_cost(on_cost, run_id, number, model, result)
        stop = from_guard_blocks(result.guard_blocks)
        if stop is not None:
            problems = [stop.reason]
        elif result.status != SessionStatus.DONE:
            problems = [f"the session ended {result.status.value}, not done"]
        else:
            problems = check_holdout_tests(
                result.structured_output, scenarios=scenarios, ac_ids=ac_ids, tests=tests
            ).problems
        _write_json(
            work / f"session-{number}.json",
            {
                "session": number,
                "tier": model.tier,
                "bundle": str(bundle),
                "result": result.model_dump(mode="json"),
                "problems": problems,
            },
        )
        if stop is not None:
            outcome = HoldoutTests("stopped", number, problems=problems, stop=stop)
            break
        if not problems:
            report = HoldoutTestReport.model_validate(result.structured_output)
            target = map_path(config, run_id)
            _write_json(target, hs_to_ac_map(report, run_id=run_id, pack_sha=pack_sha))
            outcome = HoldoutTests("ok", number, map_path=target)
            break
        emit(
            FAILED_EVENT,
            f"holdout tests {number} failed their check",
            {"session": number, "problems": problems},
        )
    if outcome is None:
        outcome = HoldoutTests(
            "failed",
            number,
            problems=problems,
            stop=StopSignal(
                StopCode.RETRY_LIMIT,
                f"the holdout tests failed their check {number} time(s)",
                "retry_limit",
                {"limit": "attempts_per_check", "sessions": number, "problems": problems},
            ),
        )
    _write_json(result_path, outcome.to_json())
    if outcome.status == "ok":
        emit(
            WRITTEN_EVENT,
            f"holdout tests written for {len(scenarios)} scenario(s)",
            {"session": number, "scenarios": list(scenarios), "map": str(outcome.map_path)},
        )
    return outcome


def _record_cost(
    on_cost: CostSink, run_id: str, number: int, model: ModelSpec, result: SessionResult
) -> None:
    from factory.checks.limits import CostEntry, run_session_name

    name = run_session_name(uuid.UUID(run_id), ROLE, number)
    on_cost(CostEntry.from_result(name, None, None, ROLE, model.tier, result))


# --------------------------------------------------------------------------- tools


def holdout_tools() -> list[Tool]:
    """The writer's tool specs: ``file_editor``, ``glob``, ``grep``; no terminal."""
    from openhands.sdk import Tool
    from openhands.tools.file_editor import FileEditorTool
    from openhands.tools.glob import GlobTool
    from openhands.tools.grep import GrepTool

    names = [tool.name for tool in (FileEditorTool, GlobTool, GrepTool)]
    if set(names) != HOLDOUT_TOOLS:
        raise ValueError(f"holdout tools {sorted(names)} are not {sorted(HOLDOUT_TOOLS)}")
    return [Tool(name=name) for name in names]


# --------------------------------------------------------------------------- host executor


class VerifierContainerExecutor:
    """Runs the holdout writer's session in a fresh verifier container (decision 0087).

    Mounts exactly: the holdout snapshot at ``/holdout`` (read-only), the run's API
    contract at ``/api-contract`` (read-only), the run's tests folder at
    ``/verifier/tests``, and the staged bundle and guard policy at ``/bundle``
    (read-only). Never a worktree, the pack snapshot, or a questions folder.
    """

    def __init__(
        self,
        config: FactoryConfig,
        *,
        run_id: str,
        pack_sha: str,
        image: str = verifier_image.IMAGE,
        network: str = verifier_image.NETWORK,
        timeout_seconds: float | None = None,
        docker: DockerCli | None = None,
        command: Sequence[str] = VERIFIER_COMMAND,
    ) -> None:
        self.config = config
        self.proxy_base_url = config.llm_proxy.url_for_containers
        self.run_id = run_id
        self.pack_sha = pack_sha
        self.image = image
        self.network = network
        ttl_seconds = config.llm_proxy.session_key_ttl_minutes * 60
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else ttl_seconds
        self.docker = docker or SubprocessDocker()
        self.command = tuple(command)

    def bundle_path_for_agent(self, bundle_path: Path) -> str:
        return f"{verifier_image.BUNDLE}/{bundle_path.name}"

    def policy(self, bundle_path: Path) -> VerifierPolicy:
        return holdout_policy(bundle_file=self.bundle_path_for_agent(bundle_path))

    def prepare(self, request: ExecutionRequest) -> ContainerSession:
        if request.role != ROLE:
            raise ValueError(f"the verifier runs only {ROLE.value} sessions, not {request.role}")
        bundle = request.bundle_path
        if bundle is None or not bundle.is_file():
            raise ValueError(f"session needs its bundle file on the host, got {bundle}")
        holdout = self.config.holdout_snapshot_dir(self.pack_sha)
        contract = api_contract_dir(self.config, self.run_id)
        tests = holdout_tests_dir(self.config, self.run_id)
        for folder in (holdout, contract, tests):
            if not folder.is_dir():
                raise HoldoutError(f"{folder} must exist before the verifier starts")
        name = f"factory-verifier-{uuid.uuid4().hex[:12]}"
        stage = writer_dir(self.config, self.run_id) / "sessions" / name / "bundle"
        stage.mkdir(parents=True)
        shutil.copyfile(bundle, stage / bundle.name)
        write_policy(self.policy(bundle), stage / Path(verifier_image.GUARD_POLICY).name)
        mounts = (
            BindMount(holdout, verifier_image.HOLDOUT, read_only=True),
            BindMount(contract, verifier_image.API_CONTRACT, read_only=True),
            BindMount(tests, verifier_image.TESTS, read_only=False),
            BindMount(stage, verifier_image.BUNDLE, read_only=True),
        )
        check_mounts(mounts, self.config, run_id=self.run_id, pack_sha=self.pack_sha)
        log_path = self.config.verifier_dir(self.run_id) / "logs" / f"{name}.log"
        return ContainerSession(name=name, mounts=mounts, log_path=log_path)

    def docker_args(self, session: ContainerSession) -> list[str]:
        return session_docker_args(
            session,
            image=self.image,
            network=self.network,
            user=VERIFIER_USER,
            workdir=verifier_image.TESTS,
            command=self.command,
        )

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


def check_mounts(
    mounts: Sequence[BindMount], config: FactoryConfig, *, run_id: str, pack_sha: str
) -> None:
    """Refuse a verifier mount that is not the run's holdout snapshot or ``verifier/`` folder.

    So no worktree, app clone, pack snapshot, or ``runs/`` folder can reach the verifier,
    and no builder mount point is used (§7.13).
    """
    allowed = (
        config.holdout_snapshot_dir(pack_sha).resolve(),
        config.verifier_dir(run_id).resolve(),
    )
    for mount in mounts:
        source = mount.source.resolve()
        if not any(source == root or source.is_relative_to(root) for root in allowed):
            raise HoldoutError(f"the verifier may not mount {source}")
        if mount.target in BUILDER_TARGETS or mount.target.startswith("/workspace/"):
            raise HoldoutError(f"the verifier may not use the builder mount {mount.target}")


# --------------------------------------------------------------------------- container side


def serve(
    stdin: bytes,
    *,
    workdir: Path = Path(verifier_image.TESTS),
    policy_path: Path = Path(verifier_image.GUARD_POLICY),
    llm_factory: Callable[[LlmSettings], LLM] = build_llm,
) -> ExecutionOutcome:
    """Run the holdout writer's session ``stdin`` describes (inside the verifier image)."""
    if not policy_path.is_file():
        raise FileNotFoundError(f"no guard policy at {policy_path}; refusing to start")
    load_policy(policy_path)
    request = from_wire(stdin)
    if request.role != ROLE:
        raise ValueError(f"the verifier serves only {ROLE.value} sessions, not {request.role}")
    request = request.model_copy(update={"mcp_config": {}, "hook_config": verifier_hook_config()})
    executor = InProcessExecutor(
        request.llm.base_url,
        workdir,
        tools_for_role=lambda _role: holdout_tools(),
        llm_factory=llm_factory,
    )
    return executor.execute(request)


__all__ = [
    "AC_INDEX_FILE",
    "BUILDER_TARGETS",
    "FAILED_EVENT",
    "HOLDOUT_TASK",
    "LEAK_WORDS",
    "MAP_FILE",
    "MAP_FORMAT",
    "SCENARIOS_FILE",
    "STAGING_ENV",
    "VERIFIER_COMMAND",
    "VERIFIER_USER",
    "WRITTEN_EVENT",
    "HoldoutCheck",
    "HoldoutError",
    "HoldoutTest",
    "HoldoutTestReport",
    "HoldoutTests",
    "ScenarioTests",
    "VerifierContainerExecutor",
    "acceptance_criteria",
    "api_contract_dir",
    "check_holdout_tests",
    "check_mounts",
    "contract_files",
    "holdout_bundle",
    "holdout_tests_dir",
    "holdout_tools",
    "hs_to_ac_map",
    "leaked_scenarios",
    "map_path",
    "name_part",
    "read_scenarios",
    "run_holdout_writer",
    "serve",
    "stage_api_contract",
    "writer_dir",
]


if __name__ == "__main__":
    raise SystemExit(main(serve_with=serve))
