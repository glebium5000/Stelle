"""Typer app for the `stelle` command."""

from typing import Annotated

import typer

from stelle import __version__

app = typer.Typer(
    name="stelle",
    help="Local data workbench, API client and PDF toolkit.",
    no_args_is_help=True,
)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"stelle {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the version and exit.",
            callback=_print_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Local data workbench, API client and PDF toolkit."""


def main() -> None:
    app()
