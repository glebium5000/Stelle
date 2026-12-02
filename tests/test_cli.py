import re

from typer.testing import CliRunner

from stelle import __version__
from stelle.cli import app

runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Strip colour codes. Rich adds them when CI forces colour output."""
    return ANSI.sub("", text)


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert plain(result.output).strip() == f"stelle {__version__}"


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    output = plain(result.output)
    assert result.exit_code == 0
    assert "Usage" in output
    assert "--version" in output
