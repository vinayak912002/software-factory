"""The ``factory`` command line (brief §5).

``factory check [PACK_PATH] [--config FILE] [--jira RECORDING_DIR]`` runs the readiness
check on the pack (brief §2) and the plan checks on the Jira plan (brief §7.4). It prints
``READY``, or ``NOT READY`` followed by one problem per line. Pack-drift findings
(``STUCK-MISSING-INFO``) do not fail readiness. They are listed after the verdict,
because each one escalates for its own task or AC when the run starts.

Exit codes: 0 ready, 1 not ready, 2 configuration error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from factory.checks import DriftFinding, ReadinessError, check_jira_plan, check_pack
from factory.config import ConfigError, FactoryConfig, get_config, load_config

EXIT_NOT_READY = 1
EXIT_CONFIG_ERROR = 2
FINDINGS_HEADER = "Drift findings (each escalates on its own; the run still starts):"

app = typer.Typer(
    help="Software factory: builds an app from a spec pack.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Software factory: builds an app from a spec pack."""


def _load(config_path: Path | None) -> FactoryConfig:
    """Load ``--config`` if given, else the process config (``FACTORY_CONFIG`` or default)."""
    try:
        return load_config(config_path) if config_path is not None else get_config()
    except ConfigError as error:
        typer.echo("Configuration error:", err=True)
        for problem in error.problems:
            typer.echo(f"- {problem}", err=True)
        raise typer.Exit(EXIT_CONFIG_ERROR) from error


def _print_findings(findings: tuple[DriftFinding, ...]) -> None:
    if findings:
        typer.echo(FINDINGS_HEADER)
        for finding in findings:
            typer.echo(f"- {finding}")


@app.command()
def check(
    pack_path: Annotated[
        Path | None,
        typer.Argument(help="The pack folder (parent of build-input/). Default: pack_path."),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option(
            "--config", help="factory.yaml to use. Default: FACTORY_CONFIG or ./factory.yaml."
        ),
    ] = None,
    jira_dir: Annotated[
        Path | None,
        typer.Option("--jira", help="Jira recording folder to check. Default: jira.recording_dir."),
    ] = None,
) -> None:
    """Check that a pack and its Jira plan are ready to build from."""
    config = _load(config_path)
    pack = pack_path if pack_path is not None else config.pack_path
    problems: list[str] = []
    try:
        check_pack(pack, config)
    except ReadinessError as error:
        problems.extend(error.problems)

    findings: tuple[DriftFinding, ...] = ()
    if pack.is_dir():
        jira = config.jira
        if jira_dir is not None:
            jira = jira.model_copy(update={"recording_dir": jira_dir})
        result = check_jira_plan(pack, jira, config.plan_checks)
        problems.extend(result.problems)
        findings = result.findings

    if problems:
        typer.echo("NOT READY")
        for problem in problems:
            typer.echo(f"- {problem}")
        _print_findings(findings)
        raise typer.Exit(EXIT_NOT_READY)
    typer.echo("READY")
    _print_findings(findings)


if __name__ == "__main__":
    app()
