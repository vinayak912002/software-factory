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
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select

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
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult, continues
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
from factory.escalation.stop_codes import (
    InfrastructureUnavailableError,
    StopSignal,
    from_guard_blocks,
)
from factory.spec.index import SpecIndex, build_spec_index

if TYPE_CHECKING:
    from openhands.sdk import LLM, Tool
    from sqlalchemy.orm import Session, sessionmaker

    from factory.checks.limits import CostEntry
    from factory.jira.plan_loader import JiraPlan
    from factory.release.rebuild import RebuildPlan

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
#: The factory's own note on reaching staging (``verifier.staging_notes``, decision 0092),
#: in the API contract next to the pack's text.
STAGING_NOTES_FILE = "staging.md"
STAGING_NOTES_HEADER = (
    "# How the tests reach the deployed application\n\n"
    "Written by the factory's operator (factory.yaml verifier.staging_notes), not part of "
    f"the spec. {STAGING_ENV} is the address named below.\n\n"
)
#: Events (``on_event`` kinds).
WRITTEN_EVENT = "holdout_tests_written"
FAILED_EVENT = "holdout_tests_failed"
#: A session ran out of room and the next continues from its files (decision 0131).
CONTINUED_EVENT = "holdout_tests_continued"
#: Running the tests (E4-S2-T2, decision 0088).
RUNNER_FILE = "holdout_pytest.py"
OUTCOMES_FILE = "outcomes.json"
OUTCOMES_FORMAT = "factory-holdout-outcomes/1"
SCENARIO_REPORT_FORMAT = "factory-hidden-scenarios/1"
#: What replaces an expected or actual value that repeats a scenario's words.
WITHHELD = "(withheld: repeats scenario text)"
#: ``docker run``'s exit code when the container could not start.
DOCKER_START_FAILED = 125
PASSED_EVENT = "hidden_scenarios_passed"
SCENARIOS_FAILED_EVENT = "hidden_scenarios_failed"
REOPENED_EVENT = "story_reopened"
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


def read_writer_retries(config: FactoryConfig, run_id: str) -> list[dict[str, Any]]:
    """The writer's ``retry-<k>.json`` files (decision 0139), oldest first."""
    work = writer_dir(config, run_id)
    paths = sorted(work.glob("retry-*.json"), key=lambda p: int(p.stem.split("-")[1]))
    return [json.loads(p.read_text(encoding="utf-8")) for p in paths]


def retry_holdout_writer(
    config: FactoryConfig, run_id: str, *, answer: str, author: str | None = None
) -> Path | None:
    """Let :func:`run_holdout_writer` try again after the owner answered its escalation.

    Moves the saved ``failed`` or ``stopped`` ``result.json`` to
    ``result-<k>.superseded.json`` and writes ``retry-<k>.json`` (``after_session``, the
    answer, its author). The next run counts its tries only from the sessions after it,
    numbers its sessions on from the old ones (so each cost row stays its own), and
    gives the first session the old problems plus the answer. Returns the retry file,
    or ``None`` when there is no failed result to retry (a repeat, or nothing ran).
    Decision 0139.
    """
    work = writer_dir(config, run_id)
    result_path = work / "result.json"
    if not result_path.is_file():
        return None
    saved = json.loads(result_path.read_text(encoding="utf-8"))
    if saved.get("status") == "ok":
        raise HoldoutError("the holdout tests were written; there is nothing to retry")
    text = answer.strip()
    if not text:
        raise HoldoutError("the answer is empty")
    retries = read_writer_retries(config, run_id)
    sessions = len(list(work.glob("session-*.json")))
    if retries and int(retries[-1]["after_session"]) == sessions:
        k = int(retries[-1]["retry"])  # interrupted after the retry file: finish it
    else:
        k = len(retries) + 1
        _write_json(
            work / f"retry-{k}.json",
            {"retry": k, "after_session": sessions, "answer": text, "author": author},
        )
    result_path.replace(work / f"result-{k}.superseded.json")
    return work / f"retry-{k}.json"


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
    notes = config.verifier.staging_notes
    if notes is not None:
        if STAGING_NOTES_FILE in texts:
            raise HoldoutError(f"verifier.api_contract: {STAGING_NOTES_FILE} is the factory's")
        text = STAGING_NOTES_HEADER + notes.strip() + "\n"
        (target / STAGING_NOTES_FILE).write_bytes(text.encode("utf-8"))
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
    previous_session: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The writer's bundle: IDs and container paths only, never scenario text.

    ``previous_session`` (decision 0131) is set when the session before ran out of room
    (context or turn limit): its files are still in the tests folder, and its own summary
    says what is left."""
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
    if previous_session is not None:
        bundle["previous_session"] = dict(previous_session)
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

    every = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(work.glob("session-*.json"), key=lambda p: int(p.stem.split("-")[1]))
    ]
    number = len(every)
    # Decision 0139: after an owner's answer to the writer's escalation, only the
    # sessions since the newest retry count; the first one starts with an empty folder.
    retries = read_writer_retries(config, run_id)
    start = int(retries[-1]["after_session"]) if retries else 0
    saved = every[start:]
    # Decision 0131 (owner's rule of 0121): a session that ran out of room is continued
    # by the next one from its files and summary, and is not one of the tries.
    tries = sum(1 for s in saved if not s.get("continued"))
    restarts = 0
    for s in reversed(saved):
        if not s.get("continued"):
            break
        restarts += 1
    problems: list[str] = list(saved[-1]["problems"]) if saved else []
    previous: dict[str, Any] | None = saved[-1].get("previous") if saved else None
    if retries and not saved:
        problems = [
            *(every[-1]["problems"] if every else []),
            f"The owner's answer to the escalation: {retries[-1]['answer']}",
        ]
    cap = config.limits.context_restarts
    outcome: HoldoutTests | None = None
    while tries < limit:
        number += 1
        if previous is None:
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
                previous_session=previous,
            ),
        )
        result = runner.run_session(ROLE, bundle, HOLDOUT_TASK, model, HoldoutTestReport)
        if on_cost is not None:
            _record_cost(on_cost, run_id, number, model, result)
        if (
            continues(result)
            and from_guard_blocks(result.guard_blocks) is None
            and (cap is None or restarts < cap)
        ):
            restarts += 1
            previous = {
                "attempt": number,
                "files": sorted(
                    p.relative_to(tests).as_posix() for p in tests.rglob("*") if p.is_file()
                ),
                "reason": f"the session stopped at its {result.stop_reason}",
            }
            if result.context_summary:
                previous["contextSummary"] = result.context_summary
            _write_json(
                work / f"session-{number}.json",
                {
                    "session": number,
                    "tier": model.tier,
                    "bundle": str(bundle),
                    "result": result.model_dump(mode="json"),
                    "problems": [],
                    "continued": True,
                    "previous": previous,
                },
            )
            emit(
                CONTINUED_EVENT,
                f"holdout tests {number} stopped at the {result.stop_reason}; the next session "
                "continues from its files",
                {"session": number, "files": previous["files"]},
            )
            problems = []
            continue
        tries += 1
        restarts = 0
        previous = None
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
                f"the holdout tests failed their check {tries} time(s)",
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


# --------------------------------------------------------------------------- hidden scenarios


class ScenarioUnavailableError(HoldoutError, InfrastructureUnavailableError):
    """The holdout tests cannot run: no ``verifier.staging_url``, Docker could not start
    the container, the run timed out, or it wrote no outcomes. ``STUCK-PERMISSION``
    (§7.10): a failure to *run* the tests is never reported as a failed scenario."""


@dataclass(frozen=True)
class ScenarioResult:
    """One hidden scenario's result: its ID, the expected and actual result, and whether
    it passed. Nothing else about a scenario ever leaves the verifier (§7.9)."""

    hs_id: str
    expected: str
    actual: str
    passed: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "hs_id": self.hs_id,
            "expected": self.expected,
            "actual": self.actual,
            "passed": self.passed,
        }

    def failure(self) -> dict[str, str]:
        """The report of a failed scenario: ``{hs_id, expected, actual}`` only."""
        return {"hs_id": self.hs_id, "expected": self.expected, "actual": self.actual}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ScenarioResult:
        return cls(
            str(data["hs_id"]), str(data["expected"]), str(data["actual"]), bool(data["passed"])
        )


@dataclass(frozen=True)
class HsMapEntry:
    ac_ids: tuple[str, ...]
    tests: tuple[tuple[str, str], ...]


def load_hs_map(path: Path) -> dict[str, HsMapEntry]:
    """Read ``hs_to_ac_map.json`` (``factory-hs-ac-map/1``): HS ID → its ACs and tests."""
    if not path.is_file():
        raise HoldoutError(f"no HS-to-AC map at {path}; run the holdout writer first")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != MAP_FORMAT:
        raise HoldoutError(f"{path} is not a {MAP_FORMAT} map")
    out: dict[str, HsMapEntry] = {}
    for hs_id, entry in dict(data.get("scenarios") or {}).items():
        acs = tuple(str(a) for a in entry.get("acs", []))
        tests = tuple((str(t["file"]), str(t["name"])) for t in entry.get("tests", []))
        if not acs or not tests:
            raise HoldoutError(f"{path}: {hs_id} needs at least one AC and one test")
        out[str(hs_id)] = HsMapEntry(acs, tests)
    if not out:
        raise HoldoutError(f"{path} maps no scenarios")
    return out


def _test_key(nodeid: str) -> tuple[str, str]:
    """``(file, function)`` of a pytest node ID: ``a/test_x.py::Cls::test_y[1]`` →
    ``("a/test_x.py", "test_y")``."""
    file, _, rest = nodeid.partition("::")
    name = rest.rsplit("::", 1)[-1].split("[", 1)[0]
    return file.replace("\\", "/"), name


def _not_passed(entry: Mapping[str, Any]) -> tuple[str, str]:
    """Expected and actual for a test that did not pass: the failed comparison when there
    was one, else the outcome and the exception's class name."""
    if "expected" in entry and "actual" in entry:
        return str(entry["expected"]), str(entry["actual"])
    outcome = str(entry.get("outcome", "failed"))
    exception = entry.get("exception")
    return "passed", f"{outcome}: {exception}" if exception else outcome


def scenario_results(
    outcomes: Mapping[str, Any],
    hs_map: Mapping[str, HsMapEntry],
    *,
    scenarios: Mapping[str, str] | None = None,
) -> list[ScenarioResult]:
    """One result per mapped scenario, in map order, from the runner's outcomes.

    A scenario passes when each of its tests ran and passed (every parametrized case). A
    test that did not run (missing, or its file failed to import) fails the scenario
    with ``actual`` ``not run``. With ``scenarios`` (HS ID → text), an expected or
    actual value that repeats :data:`LEAK_WORDS` words of a scenario is withheld.
    """
    by_test: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for entry in outcomes.get("tests", []):
        by_test.setdefault(_test_key(str(entry["nodeid"])), []).append(entry)

    def safe(value: str) -> str:
        if scenarios and leaked_scenarios(value, scenarios):
            return WITHHELD
        return value

    results: list[ScenarioResult] = []
    for hs_id, entry in hs_map.items():
        failed: tuple[str, str] | None = None
        for file, name in entry.tests:
            runs = by_test.get((file.replace("\\", "/"), name), [])
            if not runs:
                failed = ("passed", "not run")
                break
            bad = next((r for r in runs if r.get("outcome") != "passed"), None)
            if bad is not None:
                failed = _not_passed(bad)
                break
        if failed is None:
            results.append(ScenarioResult(hs_id, "passed", "passed", True))
        else:
            results.append(ScenarioResult(hs_id, safe(failed[0]), safe(failed[1]), False))
    return results


@dataclass(frozen=True)
class ScenarioRun:
    """One run of the holdout tests in the verifier container."""

    tests_dir: Path
    runner_dir: Path
    results_dir: Path
    image: str
    network: str
    staging_url: str
    timeout_seconds: int


@dataclass(frozen=True)
class ScenarioRunOutput:
    """Exit code (``None`` when it timed out) and the run's combined output."""

    exit_code: int | None
    output: str
    timed_out: bool = False


class ScenarioExecutor(Protocol):
    def run(self, run: ScenarioRun) -> ScenarioRunOutput: ...


def scenario_docker_args(run: ScenarioRun, name: str) -> list[str]:
    """The ``docker run`` arguments for a holdout test run.

    The verifier user, a read-only root, no capabilities, and exactly three mounts: the
    tests and the runner read-only, the results folder writable. No holdout, contract,
    bundle, or worktree. ``STAGING_URL`` is passed by name (``--env STAGING_URL``), so
    its value is not on the command line.
    """
    mounts = (
        (run.tests_dir, verifier_image.TESTS, True),
        (run.runner_dir, verifier_image.RUNNER, True),
        (run.results_dir, verifier_image.RESULTS, False),
    )
    args = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--read-only",
        # exec, as in the builder (decision 0092): a CLI app's tests download its binary
        # from staging into /tmp and run it. Docker's tmpfs default is noexec.
        "--tmpfs",
        f"{verifier_image.TMP}:rw,exec,nosuid",
        "--tmpfs",
        f"{verifier_image.HOME}:rw,exec,nosuid,uid={verifier_image.UID},"
        f"gid={verifier_image.GID},mode=0700",
        "--network",
        run.network,
        "--user",
        f"{verifier_image.UID}:{verifier_image.GID}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--workdir",
        verifier_image.TESTS,
        "--env",
        f"PATH={verifier_image.TEST_RUN_PATH}",
        "--env",
        STAGING_ENV,
    ]
    for source, target, read_only in mounts:
        text = str(source.resolve())
        if "," in text or "=" in text:
            raise HoldoutError(f"cannot bind-mount {text}: ',' and '=' break --mount")
        arg = f"type=bind,source={text},target={target}"
        args += ["--mount", arg + ",readonly" if read_only else arg]
    return [
        *args,
        run.image,
        verifier_image.APP_PYTHON,
        "-I",
        "-B",
        f"{verifier_image.RUNNER}/{RUNNER_FILE}",
        verifier_image.TESTS,
        f"{verifier_image.RESULTS}/{OUTCOMES_FILE}",
    ]


class DockerScenarioExecutor:
    """Runs the holdout tests with the ``docker`` CLI (decision 0088)."""

    def __init__(self, name_prefix: str = "factory-verifier-tests") -> None:
        self.name_prefix = name_prefix

    def run(self, run: ScenarioRun) -> ScenarioRunOutput:
        name = f"{self.name_prefix}-{uuid.uuid4().hex[:12]}"
        env = {**os.environ, STAGING_ENV: run.staging_url, "MSYS_NO_PATHCONV": "1"}
        try:
            done = subprocess.run(
                scenario_docker_args(run, name),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=run.timeout_seconds,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
            partial = exc.output.decode("utf-8", "replace") if exc.output else ""
            return ScenarioRunOutput(None, partial, timed_out=True)
        return ScenarioRunOutput(done.returncode, done.stdout.decode("utf-8", "replace"))


def scenario_network(config: FactoryConfig) -> str:
    """``verifier.network``, else ``staging.network``, else ``none``."""
    if config.verifier.network is not None:
        return config.verifier.network
    if config.staging is not None:
        return config.staging.network
    return "none"


def scenarios_dir(config: FactoryConfig, run_id: str, label: str) -> Path:
    """One test run's folder: ``verifier/<run-id>/scenarios/<label>/``."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", label):
        raise HoldoutError(f"scenario run label {label!r} must be a short file-name segment")
    return config.verifier_dir(run_id) / "scenarios" / label


def scenario_report_path(config: FactoryConfig, run_id: str, label: str) -> Path:
    """The run's report, outside ``verifier/`` (IDs, expected, actual only):
    ``runs/<run-id>/reports/hidden-scenarios/<label>.json``."""
    scenarios_dir(config, run_id, label)  # checks the label
    return config.reports_dir(run_id) / "hidden-scenarios" / f"{label}.json"


def run_hidden_scenarios(
    test_dir: Path,
    map_path: Path,
    *,
    results_dir: Path,
    staging_url: str,
    network: str,
    executor: ScenarioExecutor | None = None,
    image: str = verifier_image.IMAGE,
    timeout_seconds: int = 900,
    scenarios: Mapping[str, str] | None = None,
) -> list[ScenarioResult]:
    """Run the holdout tests in ``test_dir`` in the verifier container and judge each
    scenario of the map at ``map_path`` (see :func:`scenario_results`).

    The factory's runner (:mod:`factory.release.holdout_pytest`) is copied to
    ``results_dir/../runner`` and writes ``results_dir/outcomes.json``. A run that does
    not start, times out, or writes no outcomes raises :class:`ScenarioUnavailableError`.
    """
    hs_map = load_hs_map(map_path)
    if not test_dir.is_dir():
        raise HoldoutError(f"no holdout tests at {test_dir}")
    runner_dir = results_dir.parent / "runner"
    runner_dir.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).with_name(RUNNER_FILE)
    (runner_dir / RUNNER_FILE).write_bytes(source.read_bytes())
    _reset(results_dir)
    run = ScenarioRun(
        tests_dir=test_dir,
        runner_dir=runner_dir,
        results_dir=results_dir,
        image=image,
        network=network,
        staging_url=staging_url,
        timeout_seconds=timeout_seconds,
    )
    out = (executor or DockerScenarioExecutor()).run(run)
    (results_dir.parent / f"{results_dir.name}.log").write_text(
        out.output, encoding="utf-8", newline="\n"
    )
    if out.timed_out:
        raise ScenarioUnavailableError(f"the holdout test run timed out after {timeout_seconds}s")
    if out.exit_code == DOCKER_START_FAILED:
        raise ScenarioUnavailableError("Docker could not start the verifier test container")
    outcomes_file = results_dir / OUTCOMES_FILE
    if not outcomes_file.is_file():
        raise ScenarioUnavailableError(
            f"the holdout test run (exit {out.exit_code}) wrote no {OUTCOMES_FILE}"
        )
    outcomes = json.loads(outcomes_file.read_text(encoding="utf-8"))
    if outcomes.get("format") != OUTCOMES_FORMAT:
        raise ScenarioUnavailableError(f"{outcomes_file} is not a {OUTCOMES_FORMAT} file")
    return scenario_results(outcomes, hs_map, scenarios=scenarios)


@dataclass(frozen=True)
class Reopened:
    """Stories reopened from failed scenarios: by key, with the HS and AC IDs that did it."""

    ac_ids: tuple[str, ...]
    stories: tuple[str, ...]
    skipped: tuple[str, ...] = ()
    unmapped_acs: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "ac_ids": list(self.ac_ids),
            "stories": list(self.stories),
            "skipped": list(self.skipped),
            "unmapped_acs": list(self.unmapped_acs),
        }


def stories_for_acs(plan: JiraPlan, ac_ids: Sequence[str]) -> tuple[list[str], list[str]]:
    """The stories with a task citing one of ``ac_ids`` (plan order), and the ACs no task
    cites."""
    wanted = set(ac_ids)
    stories: list[str] = []
    cited: set[str] = set()
    for story in plan.stories:
        hits = {a for t in plan.tasks_of(story.key) for a in t.ac_ids if a in wanted}
        if hits:
            stories.append(story.key)
            cited |= hits
    return stories, [a for a in ac_ids if a not in cited]


def failed_acs(results: Sequence[ScenarioResult], hs_map: Mapping[str, HsMapEntry]) -> list[str]:
    """The ACs of the failed scenarios, in result then map order, each once."""
    out: list[str] = []
    for result in results:
        if not result.passed and result.hs_id in hs_map:
            out += [a for a in hs_map[result.hs_id].ac_ids if a not in out]
    return out


def reopen_stories(
    failed: Sequence[ScenarioResult],
    hs_map: Mapping[str, HsMapEntry],
    plan: JiraPlan,
    session_factory: sessionmaker[Session],
    run_uuid: uuid.UUID,
    *,
    on_event: EventSink | None = None,
) -> Reopened:
    """Set the stories linked to the failed scenarios to ``needs_rebuild`` (§7.9).

    HS → ACs through the map, ACs → stories through the plan's tasks. A story that is
    ``escalated`` waits for its owner's answer and is left as it is (``skipped``). Only
    the status changes: the story's tests and their lock stay as they are, so the rebuild
    runs against the same locked tests. One ``story_reopened`` event per story, with IDs
    only. Repeat-safe: a story already ``needs_rebuild`` is reported, not changed again.
    """
    from factory.db.models import Story as StoryRow
    from factory.db.models import StoryStatus

    emit = on_event or (lambda _kind, _message, _data: None)
    hs_ids = [r.hs_id for r in failed if not r.passed]
    ac_ids: list[str] = []
    for hs_id in hs_ids:
        if hs_id not in hs_map:
            raise HoldoutError(f"{hs_id} is not in the HS-to-AC map")
        ac_ids += [a for a in hs_map[hs_id].ac_ids if a not in ac_ids]
    keys, unmapped = stories_for_acs(plan, ac_ids)
    reopened: list[str] = []
    skipped: list[str] = []
    changed: list[str] = []
    with session_factory() as session, session.begin():
        rows = {
            row.jira_key: row
            for row in session.scalars(
                select(StoryRow).where(StoryRow.run_id == run_uuid, StoryRow.jira_key.in_(keys))
            )
        }
        for key in keys:
            row = rows.get(key)
            if row is None:
                raise HoldoutError(f"story {key} has no row in run {run_uuid}")
            if row.status == StoryStatus.ESCALATED:
                skipped.append(key)
                continue
            if row.status != StoryStatus.NEEDS_REBUILD:
                row.status = StoryStatus.NEEDS_REBUILD
                changed.append(key)
            reopened.append(key)
    for key in changed:
        story_acs = sorted({a for t in plan.tasks_of(key) for a in t.ac_ids if a in ac_ids})
        story_hs = [h for h in hs_ids if set(hs_map[h].ac_ids) & set(story_acs)]
        emit(
            REOPENED_EVENT,
            f"story {key} reopened by hidden scenario(s) {', '.join(story_hs)}",
            {"story": key, "hs_ids": story_hs, "ac_ids": story_acs},
        )
    return Reopened(tuple(ac_ids), tuple(reopened), tuple(skipped), tuple(unmapped))


@dataclass(frozen=True)
class ScenarioReport:
    """A hidden-scenario run's outcome: every result, and the stories it reopened."""

    label: str
    results: tuple[ScenarioResult, ...]
    reopened: Reopened
    #: The rebuild rounds and escalations as they stand now (decision 0137); not saved in
    #: the report, recomputed (repeat-safe) each time the report is returned.
    rebuild: RebuildPlan | None = field(default=None, compare=False)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def failures(self) -> list[dict[str, str]]:
        return [r.failure() for r in self.results if not r.passed]

    def to_json(self) -> dict[str, Any]:
        return {
            "format": SCENARIO_REPORT_FORMAT,
            "label": self.label,
            "passed": self.passed,
            "scenarios": [r.to_json() for r in self.results],
            "failures": self.failures,
            "reopened": self.reopened.to_json(),
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ScenarioReport:
        reopened = data["reopened"]
        return cls(
            label=str(data["label"]),
            results=tuple(ScenarioResult.from_json(r) for r in data["scenarios"]),
            reopened=Reopened(
                tuple(reopened["ac_ids"]),
                tuple(reopened["stories"]),
                tuple(reopened.get("skipped", [])),
                tuple(reopened.get("unmapped_acs", [])),
            ),
        )


def verify_hidden_scenarios(
    config: FactoryConfig,
    run_id: str,
    pack_sha: str,
    plan: JiraPlan,
    session_factory: sessionmaker[Session],
    *,
    label: str,
    executor: ScenarioExecutor | None = None,
    on_event: EventSink | None = None,
    reopen: bool = True,
) -> ScenarioReport:
    """Stage 7's hidden-scenario check: run the run's holdout tests against staging, then
    plan rebuild rounds for the stories of the failed scenarios.

    With ``reopen=True`` (decision 0137) :func:`factory.release.rebuild.plan_rebuild` runs
    on the results: a story gets one rebuild round (``needs_rebuild``, its locked tests
    reopened by the factory), and a story whose rounds are used up escalates
    ``STUCK-RETRY-LIMIT``. The report's ``reopened`` lists the rebuilt stories, and
    ``rebuild`` the plan; a saved report is planned again (repeat-safe), so ``rebuild``
    shows answered escalations too. With ``reopen=False`` (decision 0132) no story
    changes and ``reopened`` is empty: the failures go to the release gate as evidence.

    ``label`` names this run (for example the staging image digest's first 12
    characters); a saved report under that label is returned without running again.
    The report, ``runs/<run-id>/reports/hidden-scenarios/<label>.json``, holds each
    scenario's ID, expected result, actual result, and pass, plus the reopened stories,
    and nothing else. No ``verifier.staging_url`` → :class:`ScenarioUnavailableError`
    before anything runs.
    """
    from factory.release.rebuild import plan_rebuild

    emit = on_event or (lambda _kind, _message, _data: None)
    hs_path = map_path(config, run_id)

    def rebuild_of(results: Sequence[ScenarioResult]) -> RebuildPlan:
        return plan_rebuild(
            label,
            results,
            load_hs_map(hs_path),
            plan,
            config,
            run_id,
            session_factory,
            on_event=on_event,
        )

    report_path = scenario_report_path(config, run_id, label)
    if report_path.is_file():
        saved = ScenarioReport.from_json(json.loads(report_path.read_text(encoding="utf-8")))
        if reopen and not saved.passed:
            return replace(saved, rebuild=rebuild_of(saved.results))
        return saved
    url = config.verifier.staging_url
    if not url:
        raise ScenarioUnavailableError(
            "verifier.staging_url is not set; the tests cannot reach staging"
        )
    scenarios_path = config.holdout_snapshot_dir(pack_sha) / SCENARIOS_FILE
    if not scenarios_path.is_file():
        raise HoldoutError(f"no holdout snapshot at {scenarios_path.parent}")
    results = run_hidden_scenarios(
        holdout_tests_dir(config, run_id),
        hs_path,
        results_dir=scenarios_dir(config, run_id, label),
        staging_url=url,
        network=scenario_network(config),
        executor=executor,
        timeout_seconds=config.verifier.timeout_seconds,
        scenarios=read_scenarios(scenarios_path),
    )
    rebuild = rebuild_of(results) if reopen else None
    reopened = (
        Reopened(
            tuple(failed_acs(results, load_hs_map(hs_path))),
            rebuild.stories,
            tuple(rebuild.skipped) + tuple(r.story_key for r in rebuild.escalations),
            rebuild.unmapped_acs,
        )
        if rebuild is not None
        else Reopened((), ())
    )
    report = ScenarioReport(label, tuple(results), reopened, rebuild)
    _write_json(report_path, report.to_json())
    if report.passed:
        emit(PASSED_EVENT, f"all {len(results)} hidden scenario(s) passed", {"label": label})
    else:
        emit(
            SCENARIOS_FAILED_EVENT,
            f"{len(report.failures)} hidden scenario(s) failed",
            {"label": label, "failures": report.failures, "reopened": list(reopened.stories)},
        )
    return report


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
    "DOCKER_START_FAILED",
    "FAILED_EVENT",
    "HOLDOUT_TASK",
    "LEAK_WORDS",
    "MAP_FILE",
    "MAP_FORMAT",
    "OUTCOMES_FILE",
    "OUTCOMES_FORMAT",
    "PASSED_EVENT",
    "REOPENED_EVENT",
    "RUNNER_FILE",
    "SCENARIOS_FAILED_EVENT",
    "SCENARIOS_FILE",
    "SCENARIO_REPORT_FORMAT",
    "STAGING_ENV",
    "VERIFIER_COMMAND",
    "VERIFIER_USER",
    "WITHHELD",
    "WRITTEN_EVENT",
    "DockerScenarioExecutor",
    "HoldoutCheck",
    "HoldoutError",
    "HoldoutTest",
    "HoldoutTestReport",
    "HoldoutTests",
    "HsMapEntry",
    "Reopened",
    "ScenarioExecutor",
    "ScenarioReport",
    "ScenarioResult",
    "ScenarioRun",
    "ScenarioRunOutput",
    "ScenarioTests",
    "ScenarioUnavailableError",
    "VerifierContainerExecutor",
    "acceptance_criteria",
    "api_contract_dir",
    "check_holdout_tests",
    "check_mounts",
    "contract_files",
    "failed_acs",
    "holdout_bundle",
    "holdout_tests_dir",
    "holdout_tools",
    "hs_to_ac_map",
    "leaked_scenarios",
    "load_hs_map",
    "map_path",
    "name_part",
    "read_scenarios",
    "read_writer_retries",
    "reopen_stories",
    "retry_holdout_writer",
    "run_hidden_scenarios",
    "run_holdout_writer",
    "scenario_docker_args",
    "scenario_network",
    "scenario_report_path",
    "scenario_results",
    "scenarios_dir",
    "serve",
    "stage_api_contract",
    "stories_for_acs",
    "verify_hidden_scenarios",
    "writer_dir",
]


if __name__ == "__main__":
    raise SystemExit(main(serve_with=serve))
