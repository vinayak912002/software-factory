"""The ``factory`` command line (brief §5).

``factory check [PACK_PATH] [--config FILE] [--jira RECORDING_DIR]`` runs the readiness
check on the pack (brief §2) and the plan checks on the Jira plan (brief §7.4). It prints
``READY``, or ``NOT READY`` followed by one problem per line. Pack-drift findings
(``STUCK-MISSING-INFO``) do not fail readiness. They are listed after the verdict,
because each one escalates for its own task or AC when the run starts. Then the pack
checklist's warnings (decision 0134): behaviour a business rule leaves unsaid. They never
fail readiness.

``--holdout-coverage`` also asks one model call (through the LLM proxy) which BR and AC
IDs state each hidden scenario, and lists the scenarios the spec does not cover. Its
output names scenario behaviour: it is for the owner, never for a builder.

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
CHECKLIST_HEADER = "Pack checklist (warnings; readiness is not affected):"
COVERAGE_HEADER = "Holdout coverage (for the owner only: do not give this to any builder):"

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


def _print_checklist(pack: Path) -> None:
    from factory.checks.pack_checklist import pack_checklist
    from factory.spec import build_spec_index
    from factory.spec.index import SpecIndexError
    from factory.spec.parser import PackParseError

    try:
        warnings = pack_checklist(build_spec_index(pack))
    except (SpecIndexError, PackParseError, OSError):
        return  # the readiness problems above already say why the pack cannot be read
    if warnings:
        typer.echo(CHECKLIST_HEADER)
        for warning in warnings:
            typer.echo(f"- {warning}")


def _print_coverage(config: FactoryConfig, pack: Path) -> None:
    from factory.checks.holdout_coverage import CoverageError, check_holdout_coverage

    typer.echo(COVERAGE_HEADER)
    try:
        report = check_holdout_coverage(config, pack)
    except CoverageError as error:
        typer.echo(f"- not available: {error}")
        return
    for row in report.scenarios:
        if row.status == "covered":
            typer.echo(f"- {row.hs_id} covered by {', '.join(row.covered_by) or '?'}")
        else:
            cited = f" (partly by {', '.join(row.covered_by)})" if row.covered_by else ""
            typer.echo(f"- {row.hs_id} {row.status}{cited}: {row.missing}")
    typer.echo(
        f"- {len(report.gaps)} of {len(report.scenarios)} scenario(s) not fully covered; "
        f"{report.cost_usd:.4f} USD; report {report.path}"
    )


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
    holdout_coverage: Annotated[
        bool,
        typer.Option(
            "--holdout-coverage",
            help="Also ask one model call which spec IDs state each hidden scenario "
            "(LLM proxy; a few cents). Owner only.",
        ),
    ] = False,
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
    _print_checklist(pack)
    if holdout_coverage:
        _print_coverage(config, pack)


if __name__ == "__main__":
    app()
