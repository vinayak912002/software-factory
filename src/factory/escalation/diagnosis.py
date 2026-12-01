"""The diagnosis session: a short, AI-labeled explanation of one escalation (brief §7.6, §7.10).

After a stop, the ``escalate`` node hands on an
:class:`~factory.escalation.stop_codes.EscalationRequest`. :func:`run_diagnosis` runs one
``diagnosis`` session on it and returns the explanation, prefixed with :data:`LABEL`, for
the escalation issue (E2-S4). Decision 0049 records the choices below.

- **Read only.** The session gets the read-only tools :data:`READ_ONLY_TOOL_NAMES`
  (:func:`read_only_tools`; no editor, writer, or terminal), the guard policy of a
  read-only role (``policy_for_role`` gives it no editable paths), and a bundle that names
  only what it may read: the escalation, the config with secrets removed, the run's trace
  ID, the story's test logs, and the task's session files (which hold each session's tool
  calls, as the trace spans do).
- **Structured output.** :class:`Diagnosis` is the ``finish`` output: an explanation of
  at most :data:`MAX_EXPLANATION_CHARS` characters, the evidence, and the unknowns. The
  factory adds the label, so the agent cannot drop it.
- **Handoff record (decision 0038).** A diagnosis of the factory's work saves its §7.8
  record under the escalation's story and task through the record sink. A budget stop
  (the cost tracker's ``task_budget_usd`` or ``budget_stop_ratio`` limit, or the runner's
  ``BudgetExhaustedError``) saves none: :func:`is_budget_stop` reads the escalation's
  source (detector and ``details``), never its stop code alone.
- **Never blocks the escalation.** When the session fails, stops, or cannot start (no
  budget left, for example), the text says the diagnosis is unavailable and why, and a
  ``diagnosis_failed`` event is written; the escalation goes on.
- **Repeat-safe.** The outcome is saved at ``rpi_dir/diagnosis-<escalation-id>.json``
  before the record and the cost are sent; a rerun reuses it and runs no new session.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from factory.agents.guard_checks import GuardPolicy
from factory.agents.guards import policy_for_role
from factory.agents.runner import AgentRunner, ModelSpec, SessionResult
from factory.checks.limits import DETECTOR as LIMIT_DETECTOR
from factory.checks.limits import CostEntry, CostSink
from factory.config import FactoryConfig
from factory.db.models import Role, SessionStatus
from factory.escalation.stop_codes import EscalationRequest
from factory.observability.tracing import Scrubber, trace_id_hex
from factory.records.schema import session_name
from factory.records.sink import RecordSink, build_record

if TYPE_CHECKING:
    from openhands.sdk import Tool

#: The prefix of every diagnosis text (brief §7.10 step 2: labeled as AI-written).
LABEL = "AI-written diagnosis:"
#: The longest explanation the session may return.
MAX_EXPLANATION_CHARS = 1200
#: The only tools a diagnosis session gets. Each is an ``openhands-tools`` 1.62.0 tool
#: whose ``ToolAnnotations`` set ``readOnlyHint=True`` (decision 0049).
READ_ONLY_TOOL_NAMES: tuple[str, ...] = ("read_file", "list_directory", "glob", "grep")
#: The cost tracker's limit names (``checks.limits``) that make a stop a budget stop.
BUDGET_LIMITS: frozenset[str] = frozenset({"task_budget_usd", "budget_stop_ratio"})
#: Errors raised by the runner's spend cap (``BudgetView``, which reads the cost tracker).
BUDGET_ERRORS: frozenset[str] = frozenset({"BudgetExhaustedError"})
#: The ``detector`` of a stop raised from an error (``stop_codes.from_error``).
ERROR_DETECTOR = "error"

DIAGNOSIS_EVENT = "diagnosis"
DIAGNOSIS_FAILED_EVENT = "diagnosis_failed"
BUNDLE_VERSION = 1

#: ``(kind, message, data)``, as the runner's and the chain's event sinks take them.
EventSink = Callable[[str, str, dict[str, Any]], None]


class DiagnosisError(ValueError):
    """The diagnosis cannot be set up: a tool that is not read-only, or a bad request."""


class Diagnosis(BaseModel):
    """The diagnosis session's ``finish`` output."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    explanation: str = Field(
        min_length=1,
        max_length=MAX_EXPLANATION_CHARS,
        description="Why the task stopped, from the evidence; no label, no headings.",
    )
    evidence: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Each file (and line or field) the explanation relies on.",
    )
    unknowns: list[str] = Field(
        default_factory=list,
        max_length=5,
        description="What the files did not show.",
    )


# --- read-only access -------------------------------------------------------------------


def check_read_only(tool_names: Sequence[str]) -> None:
    """Raise :class:`DiagnosisError` unless every name is in :data:`READ_ONLY_TOOL_NAMES`."""
    extra = sorted(set(tool_names) - set(READ_ONLY_TOOL_NAMES))
    if extra:
        raise DiagnosisError(f"diagnosis sessions are read-only; tools not allowed: {extra}")


def read_only_tools() -> list[Tool]:
    """The diagnosis session's tool specs, for ``InProcessExecutor(tools_for_role=...)``.

    Importing each tool's class registers it with the SDK under its name.
    """
    from openhands.sdk import Tool
    from openhands.tools.gemini import ListDirectoryTool, ReadFileTool
    from openhands.tools.glob import GlobTool
    from openhands.tools.grep import GrepTool

    names = [tool.name for tool in (ReadFileTool, ListDirectoryTool, GlobTool, GrepTool)]
    check_read_only(names)
    return [Tool(name=name) for name in names]


def diagnosis_policy(config: FactoryConfig) -> GuardPolicy:
    """The builder guards' policy for a diagnosis session: nothing is editable."""
    policy = policy_for_role(config, Role.DIAGNOSIS)
    if policy.editable:
        raise DiagnosisError(f"diagnosis policy allows edits: {list(policy.editable)}")
    return policy


# --- the escalation's source ----------------------------------------------------------------


def is_budget_stop(escalation: EscalationRequest) -> bool:
    """True when the cost tracker stopped the task (decision 0038, item 5).

    The source is the detector and its ``details``: a limit check whose ``limit`` is a
    budget (:data:`BUDGET_LIMITS`), or the runner's spend cap (:data:`BUDGET_ERRORS`).
    Timers, the stall watchdog, and the context limit are ``STUCK-LIMIT`` too, but they
    are about the factory's work.
    """
    details = escalation.details
    if escalation.detector == LIMIT_DETECTOR:
        return details.get("limit") in BUDGET_LIMITS
    if escalation.detector == ERROR_DETECTOR:
        return details.get("error") in BUDGET_ERRORS
    return False


def label(explanation: str) -> str:
    """``explanation`` with :data:`LABEL` in front."""
    return f"{LABEL} {explanation.strip()}"


def diagnosis_text(diagnosis: Diagnosis) -> str:
    """The labeled text for the issue: the explanation, then the evidence and unknowns."""
    lines = [label(diagnosis.explanation)]
    if diagnosis.evidence:
        lines += ["", "Evidence:", *(f"- {item}" for item in diagnosis.evidence)]
    if diagnosis.unknowns:
        lines += ["", "Not known:", *(f"- {item}" for item in diagnosis.unknowns)]
    return "\n".join(lines)


def unavailable_text(why: str) -> str:
    """The labeled text when no diagnosis could be written."""
    return label(f"not available; {why}. The escalation's own reason and details stand.")


# --- the bundle -------------------------------------------------------------------------


def safe_config(config: FactoryConfig) -> dict[str, Any]:
    """The config as JSON without ``env``, with secret-looking names and values removed."""
    data = config.model_dump(mode="json", exclude={"env"})
    scrubbed: dict[str, Any] = Scrubber.from_config(config).value(data)
    return scrubbed


#: The folder next to a bundle that holds the files its session may read (decision 0143).
#: The builder container stages it inside ``/bundle`` with the bundle
#: (``BuilderContainerExecutor.prepare``), so the same relative paths resolve there and
#: on the host.
FILES_SUFFIX = ".files"


def bundle_files_dir(bundle: Path) -> Path:
    """``<bundle stem>.files/`` next to ``bundle``."""
    return bundle.with_name(bundle.stem + FILES_SUFFIX)


def source_folders(config: FactoryConfig, escalation: EscalationRequest) -> dict[str, Path]:
    """The host folders a diagnosis reads: the story's test logs and the task's files."""
    run, story, task = escalation.run_id, escalation.story_key, escalation.task_key
    return {"logs": config.logs_dir(run) / story, "task_files": config.rpi_dir(run, story, task)}


def read_only_paths(bundle: Path) -> dict[str, str]:
    """The ``read_only`` folders, relative to the bundle's own folder (decision 0143).

    Host paths do not exist inside the builder container (run 9's #111 read nothing), so
    the folders are copied next to the bundle by :func:`stage_read_only` and named by a
    path that resolves in both places.
    """
    files = bundle_files_dir(bundle).name
    return {"logs": f"{files}/logs", "task_files": f"{files}/task_files"}


def stage_read_only(config: FactoryConfig, escalation: EscalationRequest, bundle: Path) -> None:
    """Copy :func:`source_folders` into ``<bundle>.files/``; a missing folder stays empty."""
    target = bundle_files_dir(bundle)
    for name, source in source_folders(config, escalation).items():
        dest = target / name
        if source.is_dir():
            shutil.copytree(source, dest, dirs_exist_ok=True)
        else:
            dest.mkdir(parents=True, exist_ok=True)


def diagnosis_bundle(
    config: FactoryConfig, escalation: EscalationRequest, bundle: Path
) -> dict[str, Any]:
    """The bundle of one diagnosis session (see the prompt, ``prompts/diagnosis.md``)."""
    return {
        "version": BUNDLE_VERSION,
        "role": Role.DIAGNOSIS.value,
        "escalation": escalation.to_json(),
        "config": safe_config(config),
        "trace": {"trace_id": trace_id_hex(escalation.run_id)},
        "read_only": read_only_paths(bundle),
        "tools": list(READ_ONLY_TOOL_NAMES),
        "guard_policy": diagnosis_policy(config).model_dump(mode="json"),
        "label": LABEL,
        "max_explanation_chars": MAX_EXPLANATION_CHARS,
    }


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    temp.write_text(text, encoding="utf-8", newline="\n")
    temp.replace(path)


def outcome_path(config: FactoryConfig, escalation: EscalationRequest) -> Path:
    """Where a diagnosis's outcome is saved, so a rerun reuses it."""
    rpi = config.rpi_dir(escalation.run_id, escalation.story_key, escalation.task_key)
    return rpi / f"diagnosis-{escalation.escalation_id}.json"


def _session_number(config: FactoryConfig, escalation: EscalationRequest) -> int:
    """One more than the task's saved diagnoses: the attempt in the session name."""
    folder = outcome_path(config, escalation).parent
    return len(list(folder.glob("diagnosis-*.json"))) + 1 if folder.is_dir() else 1


# --- the session --------------------------------------------------------------------------


def _text_for(result: SessionResult) -> tuple[str, str | None]:
    """The labeled text, and why it is unavailable (``None`` when the session wrote one)."""
    if result.status == SessionStatus.DONE and result.structured_output is not None:
        return diagnosis_text(Diagnosis.model_validate(result.structured_output)), None
    why = f"the diagnosis session ended {result.status.value}"
    if result.stop_reason:
        why += f" ({result.stop_reason})"
    return unavailable_text(why), why


def run_diagnosis(
    escalation: EscalationRequest,
    runner: AgentRunner,
    *,
    config: FactoryConfig,
    record_sink: RecordSink | None = None,
    on_cost: CostSink | None = None,
    on_event: EventSink | None = None,
) -> str:
    """Run one diagnosis session on ``escalation`` and return its labeled explanation.

    The text always starts with :data:`LABEL`. A work escalation's session saves one
    handoff record under its story and task through ``record_sink``; a budget stop's
    saves none. Each session's cost goes to ``on_cost``. On a rerun the saved outcome is
    reused and no session runs; the record and the cost sinks are idempotent, so they
    are called again safely.
    """
    if not escalation.story_key or not escalation.task_key:
        raise DiagnosisError(
            f"escalation {escalation.escalation_id} names no story or task to diagnose"
        )
    emit = on_event or (lambda _kind, _message, _data: None)
    saved_path = outcome_path(config, escalation)
    budget_stop = is_budget_stop(escalation)
    base = {"escalation_id": escalation.escalation_id, "stop_code": escalation.code.value}

    if saved_path.is_file():
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        number = int(saved["session"])
        text = str(saved["text"])
        result = SessionResult.model_validate(saved["result"]) if saved["result"] else None
        tier = str(saved["tier"])
    else:
        number = _session_number(config, escalation)
        model = ModelSpec.for_role(config, Role.DIAGNOSIS)
        tier = model.tier
        bundle = (
            config.bundles_dir(escalation.run_id, escalation.story_key)
            / f"{escalation.task_key}.diagnosis-{number}.json"
        )
        stage_read_only(config, escalation, bundle)
        _write_json(bundle, diagnosis_bundle(config, escalation, bundle))
        result = None
        try:
            result = runner.run_session(
                Role.DIAGNOSIS, bundle, escalation.task_key, model, Diagnosis
            )
        except Exception as error:  # the escalation must go on without a diagnosis
            reason = f"the diagnosis session could not run ({type(error).__name__}: {error})"
            text = unavailable_text(reason)
            emit(DIAGNOSIS_FAILED_EVENT, reason, {**base, "error": type(error).__name__})
        else:
            text, why = _text_for(result)
            if why is not None:
                emit(DIAGNOSIS_FAILED_EVENT, why, {**base, "status": result.status.value})
        _write_json(
            saved_path,
            {
                "escalation_id": escalation.escalation_id,
                "session": number,
                "tier": tier,
                "bundle": str(bundle),
                "budget_stop": budget_stop,
                "result": result.model_dump(mode="json") if result else None,
                "text": text,
            },
        )
        emit(
            DIAGNOSIS_EVENT,
            f"{escalation.task_key}: diagnosis {number} of escalation "
            f"{escalation.escalation_id} written",
            {**base, "session": number, "budget_stop": budget_stop},
        )

    if result is None:
        return text
    name = session_name(
        escalation.run_id, escalation.story_key, escalation.task_key, Role.DIAGNOSIS, number
    )
    if on_cost is not None:
        on_cost(
            CostEntry.from_result(
                name, escalation.story_key, escalation.task_key, Role.DIAGNOSIS, tier, result
            )
        )
    if record_sink is not None and not budget_stop:
        built = build_record(name, result)
        if built.problems:
            emit(
                "record_notes_dropped",
                f"{name}: agent notes failed the §7.8 check",
                {**base, "session": name, "problems": built.problems},
            )
        record_sink(built.record)
    return text


__all__ = [
    "BUDGET_ERRORS",
    "BUDGET_LIMITS",
    "DIAGNOSIS_EVENT",
    "DIAGNOSIS_FAILED_EVENT",
    "FILES_SUFFIX",
    "LABEL",
    "MAX_EXPLANATION_CHARS",
    "READ_ONLY_TOOL_NAMES",
    "Diagnosis",
    "DiagnosisError",
    "bundle_files_dir",
    "check_read_only",
    "diagnosis_bundle",
    "diagnosis_policy",
    "diagnosis_text",
    "is_budget_stop",
    "label",
    "outcome_path",
    "read_only_paths",
    "read_only_tools",
    "run_diagnosis",
    "safe_config",
    "source_folders",
    "stage_read_only",
]
