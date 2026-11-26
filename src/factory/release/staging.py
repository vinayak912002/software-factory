"""Stage 7's staging deploy: run the configured steps on the merged app (§3, §7.13).

Decision 0085. The steps come from ``factory.yaml`` ``staging`` (:class:`StagingConfig`),
not from the pack. A pack's release plan is prose, and its commands include publishing
steps (``cargo publish``, a GitHub release) that must never run at staging.

:func:`deploy_to_staging`:

1. Makes the staging checkout ``<runs>/<run>/staging/checkout/``. This is a standalone
   clone of the app clone, detached at the default branch's commit, or at ``commit``
   when one is given.
2. Works out the build's digest. With ``image_digest`` given, that digest is used.
   Otherwise ``digest_command`` runs in a container, and the last line of its output is
   the digest.
3. Skips the deploy when the digest matches ``reports/staging/current.json``, the run's
   last successful deploy. The current record comes back with ``reused=True``.
4. Otherwise cleans the checkout and runs each ``staging.health`` check (decision 0086),
   in a container like a step. A failing check is tried again up to
   ``staging.health_retries`` more times, ``staging.health_retry_seconds`` apart. One that
   still fails records the deploy as ``unavailable``, runs no step, and raises
   :class:`StagingUnavailableError` (``STUCK-PERMISSION``, §7.10).
5. Then runs each step in order. Each step runs in a fresh
   container of ``staging.image``, on ``staging.network``, with the checkout at
   ``/workspace``. It gets the variables named in ``staging.env``, passed by name only.
   A step that fails or times out halts the deploy, and the later steps are recorded as
   ``skipped``.
6. Writes ``reports/staging/deploy-<n>.json`` (``factory-staging-deploy/1``) and its log
   ``deploy-<n>.log``. The log is scrubbed of the factory's secrets and the staging
   variables' values. After a full pass it also writes ``current.json``. E4-S3-T1 copies
   these files into ``evidence/``.

Before any of this, every variable named in ``staging.env`` must be set and not empty in
``environ``. A missing one raises :class:`StagingUnavailableError` naming it (never its
value), and nothing runs or is recorded (decision 0086).

A rerun is safe (§7.1). A deploy that finished is reused when its digest matches. A
deploy that was cut off before its record was written reuses the same number.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from factory.agents import builder_image
from factory.checks.limits import Now, utc_now
from factory.config import FactoryConfig, StagingConfig, StagingStep
from factory.escalation.stop_codes import InfrastructureUnavailableError
from factory.graph.worktree import WorkspaceError, checkout_commit
from factory.observability.events import EventSink
from factory.observability.tracing import Scrubber
from factory.rpi.test_runner import (
    ContainerCommand,
    ContainerExecutor,
    ContainerOutput,
    DockerExecutor,
    Mount,
)

SCHEMA = "factory-staging-deploy/1"
#: The name the digest command is logged under; no step may use it.
DIGEST_STEP = "digest"
CURRENT_FILE = "current.json"

STAGING_DEPLOYED_EVENT = "staging_deployed"
STAGING_FAILED_EVENT = "staging_failed"
STAGING_SKIPPED_EVENT = "staging_skipped"
STAGING_UNAVAILABLE_EVENT = "staging_unavailable"

StepResult = Literal["pass", "fail", "skipped"]
Status = Literal["deployed", "failed", "unavailable"]
Sleep = Callable[[float], None]
DigestSource = Literal["command", "given"]


class StagingError(Exception):
    """Staging cannot start: no ``staging`` section, no app clone, or no digest."""


class StagingUnavailableError(StagingError, InfrastructureUnavailableError):
    """A staging variable is not set, or a health check still fails after its retries.

    Its ``stop_code`` is ``STUCK-PERMISSION`` (:func:`stop_codes.from_error`). ``missing``
    names the unset variables; ``result`` is the recorded ``unavailable`` deploy, or
    ``None`` when nothing ran.
    """

    def __init__(
        self,
        message: str,
        *,
        missing: Sequence[str] = (),
        result: StagingResult | None = None,
    ) -> None:
        super().__init__(message)
        self.missing = tuple(missing)
        self.result = result


@dataclass(frozen=True)
class HealthTry:
    """One try of a health check. ``exit_code`` is ``None`` when it timed out."""

    exit_code: int | None
    seconds: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return not self.timed_out and self.exit_code == 0

    def to_json(self) -> dict[str, Any]:
        return {
            "exitCode": self.exit_code,
            "seconds": round(self.seconds, 3),
            "timedOut": self.timed_out,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> HealthTry:
        return cls(data["exitCode"], float(data["seconds"]), bool(data["timedOut"]))


@dataclass(frozen=True)
class HealthRecord:
    """One health check's outcome over all its tries (at most ``1 + health_retries``)."""

    name: str
    command: str
    tries: tuple[HealthTry, ...]

    @property
    def result(self) -> Literal["pass", "fail"]:
        return "pass" if self.tries and self.tries[-1].ok else "fail"

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "result": self.result,
            "tries": [t.to_json() for t in self.tries],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> HealthRecord:
        return cls(
            data["name"], data["command"], tuple(HealthTry.from_json(t) for t in data["tries"])
        )


@dataclass(frozen=True)
class StepRecord:
    """One step's outcome. ``exit_code`` is ``None`` when it timed out or did not run."""

    name: str
    command: str
    result: StepResult
    exit_code: int | None = None
    seconds: float = 0.0
    timed_out: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "result": self.result,
            "exitCode": self.exit_code,
            "seconds": round(self.seconds, 3),
            "timedOut": self.timed_out,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> StepRecord:
        return cls(
            name=data["name"],
            command=data["command"],
            result=data["result"],
            exit_code=data["exitCode"],
            seconds=float(data["seconds"]),
            timed_out=bool(data["timedOut"]),
        )


@dataclass(frozen=True)
class StagingResult:
    """One staging deploy, as saved in ``deploy-<n>.json``.

    ``reused`` is true when this call ran nothing because the digest was already deployed.
    """

    run_id: str
    deploy: int
    commit: str
    digest: str
    digest_source: DigestSource
    status: Status
    steps: tuple[StepRecord, ...]
    record_path: Path
    log_path: Path
    started_at: str
    finished_at: str
    health: tuple[HealthRecord, ...] = ()
    reused: bool = False

    @property
    def passed(self) -> bool:
        return self.status == "deployed"

    @property
    def failed_step(self) -> str | None:
        return next((s.name for s in self.steps if s.result == "fail"), None)

    @property
    def failed_check(self) -> str | None:
        return next((h.name for h in self.health if h.result == "fail"), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "runId": self.run_id,
            "deploy": self.deploy,
            "commit": self.commit,
            "digest": self.digest,
            "digestSource": self.digest_source,
            "status": self.status,
            "health": [check.to_json() for check in self.health],
            "steps": [step.to_json() for step in self.steps],
            "log": self.log_path.name,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
        }


def staging_checkout_dir(config: FactoryConfig, run_id: str) -> Path:
    """The run's staging checkout, mounted at ``/workspace`` in every staging container."""
    return config.runs_dir(run_id) / "staging" / "checkout"


def deploy_record_path(config: FactoryConfig, run_id: str, deploy: int) -> Path:
    return config.staging_dir(run_id) / f"deploy-{deploy}.json"


def read_deploy(path: Path) -> StagingResult:
    """Load a ``deploy-<n>.json`` (or ``current.json``) record."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA:
        raise StagingError(f"{path} is not a {SCHEMA} record")
    record = path.parent / f"deploy-{data['deploy']}.json"
    return StagingResult(
        run_id=data["runId"],
        deploy=int(data["deploy"]),
        commit=data["commit"],
        digest=data["digest"],
        digest_source=data["digestSource"],
        status=data["status"],
        steps=tuple(StepRecord.from_json(s) for s in data["steps"]),
        record_path=record,
        log_path=path.parent / data["log"],
        started_at=data["startedAt"],
        finished_at=data["finishedAt"],
        health=tuple(HealthRecord.from_json(h) for h in data.get("health", [])),
    )


def current_deploy(config: FactoryConfig, run_id: str) -> StagingResult | None:
    """The run's last successful deploy, or ``None`` when nothing is deployed yet."""
    path = config.staging_dir(run_id) / CURRENT_FILE
    return read_deploy(path) if path.is_file() else None


def missing_env(staging: StagingConfig, environ: Mapping[str, str]) -> list[str]:
    """The ``staging.env`` names that are unset or empty in ``environ``, in config order."""
    return [name for name in staging.env if not environ.get(name)]


def deploy_to_staging(
    config: FactoryConfig,
    *,
    run_id: str,
    image_digest: str | None = None,
    commit: str | None = None,
    executor: ContainerExecutor | None = None,
    environ: Mapping[str, str] | None = None,
    on_event: EventSink | None = None,
    now: Now = utc_now,
    sleep: Sleep = time.sleep,
) -> StagingResult:
    """Deploy the merged app to staging unless this digest is already there.

    ``commit`` defaults to the app clone's ``app_default_branch``. ``environ`` is where
    the ``staging.env`` values come from (default ``os.environ``). It is used only to
    scrub those values from the log, because Docker reads them from its own environment,
    and to check that each is set.

    Raises :class:`StagingUnavailableError` (``STUCK-PERMISSION``) when a ``staging.env``
    variable is missing, before anything runs, or when a health check still fails after
    its retries, after the ``unavailable`` deploy is recorded. ``sleep`` waits between a
    health check's tries.
    """
    staging = _staging(config)
    environ = os.environ if environ is None else environ
    missing = missing_env(staging, environ)
    if missing:
        message = f"staging.env variables are not set: {', '.join(missing)}"
        if on_event is not None:
            on_event(STAGING_UNAVAILABLE_EVENT, message, {"missing": missing})
        raise StagingUnavailableError(message, missing=missing)
    executor = executor or DockerExecutor(name_prefix="factory-staging")
    app = config.app_dir()
    if not (app / ".git").exists():
        raise StagingError(f"no app clone at {app}; stage 6 merges into it first")
    commit = commit or _rev_parse(app, f"refs/heads/{config.app_default_branch}")
    checkout = staging_checkout_dir(config, run_id)
    try:
        checkout_commit(app, checkout, commit)
    except WorkspaceError as exc:
        raise StagingError(f"cannot check out {commit[:12]} for staging: {exc}") from exc

    scrubber = Scrubber.from_config(config).with_secrets(
        *(environ.get(name, "") for name in staging.env)
    )
    mounts = (Mount(checkout, builder_image.WORKSPACE, read_only=False),)

    def run(script: str) -> tuple[ContainerOutput, float]:
        command = ContainerCommand(
            image=staging.image,
            mounts=mounts,
            script=script,
            network=staging.network,
            timeout_seconds=staging.timeout_seconds,
            env_names=tuple(staging.env),
        )
        started = time.monotonic()
        out = executor.run(command)
        return out, time.monotonic() - started

    started_at: datetime = now()
    log: list[str] = []
    source: DigestSource
    if image_digest is not None:
        digest, source = image_digest.strip(), "given"
        if not digest:
            raise StagingError("image_digest is empty")
    else:
        out, seconds = run(staging.digest_command)
        log.append(_log_block(DIGEST_STEP, staging.digest_command, out, seconds, scrubber))
        digest, source = _last_line(out.output), "command"
        if out.timed_out or out.exit_code != 0 or not digest:
            status = "timed out" if out.timed_out else f"exit {out.exit_code}"
            raise StagingError(
                f"staging.digest_command gave no digest ({status}): "
                f"{scrubber.text(_last_line(out.output) or 'no output')}"
            )

    current = current_deploy(config, run_id)
    if current is not None and current.digest == digest:
        if on_event is not None:
            on_event(
                STAGING_SKIPPED_EVENT,
                f"staging already runs {digest} (deploy {current.deploy})",
                {"digest": digest, "deploy": current.deploy, "commit": current.commit},
            )
        return replace(current, reused=True)

    deploy = _next_deploy(config, run_id)
    checkout_commit(app, checkout, commit, clean=True)
    health = _health_checks(staging, run, sleep, log, scrubber)
    unavailable = any(check.result == "fail" for check in health)
    steps: list[StepRecord] = []
    halted = unavailable
    for step in staging.steps:
        if halted:
            why = "staging is unavailable" if unavailable else "an earlier step failed"
            steps.append(StepRecord(step.name, step.command, "skipped"))
            log.append(f"\n=== step {step.name}: skipped ({why})\n")
            continue
        out, seconds = run(step.command)
        ok = not out.timed_out and out.exit_code == 0
        log.append(_log_block(step.name, step.command, out, seconds, scrubber))
        steps.append(
            StepRecord(
                step.name,
                step.command,
                "pass" if ok else "fail",
                exit_code=None if out.timed_out else out.exit_code,
                seconds=seconds,
                timed_out=out.timed_out,
            )
        )
        halted = not ok

    record = deploy_record_path(config, run_id, deploy)
    result = StagingResult(
        run_id=run_id,
        deploy=deploy,
        commit=commit,
        digest=digest,
        digest_source=source,
        status="unavailable" if unavailable else "failed" if halted else "deployed",
        steps=tuple(steps),
        record_path=record,
        log_path=record.with_suffix(".log"),
        started_at=started_at.isoformat(),
        finished_at=now().isoformat(),
        health=health,
    )
    header = f"# staging deploy {deploy} run {run_id} commit {commit} digest {digest}\n"
    _write_atomic(result.log_path, header + "".join(log))
    _write_atomic(record, json.dumps(result.to_json(), indent=2) + "\n")
    if result.passed:
        _write_atomic(record.parent / CURRENT_FILE, json.dumps(result.to_json(), indent=2) + "\n")
    if unavailable:
        tries = len(health[-1].tries)
        what = f"unavailable: health check {result.failed_check} failed {tries} time(s)"
        kind = STAGING_UNAVAILABLE_EVENT
    elif result.passed:
        what, kind = "deployed", STAGING_DEPLOYED_EVENT
    else:
        what, kind = f"failed at step {result.failed_step}", STAGING_FAILED_EVENT
    if on_event is not None:
        on_event(
            kind,
            f"staging deploy {deploy} {what} ({digest})",
            {
                "deploy": deploy,
                "digest": digest,
                "commit": commit,
                "status": result.status,
                "failedStep": result.failed_step,
                "failedCheck": result.failed_check,
                "record": record.relative_to(config.workspace_root).as_posix(),
            },
        )
    if unavailable:
        raise StagingUnavailableError(f"staging deploy {deploy} {what}", result=result)
    return result


# --- helpers ---------------------------------------------------------------------------


def _staging(config: FactoryConfig) -> StagingConfig:
    if config.staging is None:
        raise StagingError("factory.yaml has no staging section (decision 0085)")
    if config.runtime.orchestrator != "host":
        raise StagingError("runtime.orchestrator 'container' is not supported in the MVP")
    return config.staging


def _health_checks(
    staging: StagingConfig,
    run: Callable[[str], tuple[ContainerOutput, float]],
    sleep: Sleep,
    log: list[str],
    scrubber: Scrubber,
) -> tuple[HealthRecord, ...]:
    """Run each health check, retrying a failure; stop at the first that never passes."""
    records: list[HealthRecord] = []
    for check in staging.health:
        record = _health_check(check, staging, run, sleep, log, scrubber)
        records.append(record)
        if record.result == "fail":
            break
    return tuple(records)


def _health_check(
    check: StagingStep,
    staging: StagingConfig,
    run: Callable[[str], tuple[ContainerOutput, float]],
    sleep: Sleep,
    log: list[str],
    scrubber: Scrubber,
) -> HealthRecord:
    tries: list[HealthTry] = []
    for number in range(1, staging.health_retries + 2):
        if number > 1:
            sleep(staging.health_retry_seconds)
        out, seconds = run(check.command)
        name = f"health {check.name} try {number}"
        log.append(_log_block(name, check.command, out, seconds, scrubber))
        attempt = HealthTry(None if out.timed_out else out.exit_code, seconds, out.timed_out)
        tries.append(attempt)
        if attempt.ok:
            break
    return HealthRecord(check.name, check.command, tuple(tries))


def _rev_parse(repo: Path, ref: str) -> str:
    done = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise StagingError(f"the app clone has no {ref}")
    return done.stdout.strip()


def _last_line(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _log_block(
    name: str, script: str, out: ContainerOutput, seconds: float, scrubber: Scrubber
) -> str:
    status = "timed out" if out.timed_out else f"exit {out.exit_code}"
    # Line by line: Scrubber.text shortens long values, which would cut the log.
    text = "".join(scrubber.text(line) for line in out.output.rstrip().splitlines(keepends=True))
    head = f"\n=== step {name}: {scrubber.text(script)}\n"
    return f"{head}{text}\n=== step {name}: {status} ({seconds:.1f}s)\n"


def _next_deploy(config: FactoryConfig, run_id: str) -> int:
    """One more than the highest saved record; a cut-off deploy saved none, so n reruns."""
    folder = config.staging_dir(run_id)
    numbers = [0]
    for path in folder.glob("deploy-*.json"):
        suffix = path.stem.removeprefix("deploy-")
        if suffix.isdigit():
            numbers.append(int(suffix))
    return max(numbers) + 1


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    tmp.replace(path)
