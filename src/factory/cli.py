"""The ``factory`` command line (brief §5).

``factory check [PACK_PATH] [--config FILE]`` runs the readiness check (brief §2) and
prints ``READY``, or ``NOT READY`` followed by one problem per line.

Exit codes: 0 ready, 1 not ready, 2 configuration error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from factory.checks import ReadinessError, check_pack
from factory.config import ConfigError, FactoryConfig, get_config, load_config

EXIT_NOT_READY = 1
EXIT_CONFIG_ERROR = 2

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
) -> None:
    """Check that a pack is ready to build from."""
    config = _load(config_path)
    try:
        check_pack(pack_path if pack_path is not None else config.pack_path, config)
    except ReadinessError as error:
        typer.echo("NOT READY")
        for problem in error.problems:
            typer.echo(f"- {problem}")
        raise typer.Exit(EXIT_NOT_READY) from error
    typer.echo("READY")


if __name__ == "__main__":
    app()
