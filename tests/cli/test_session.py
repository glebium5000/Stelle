"""`stelle stop`, `stelle open` and `stelle status` against a real `stelle serve` in another
process."""

import html
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from stelle.cli import app
from stelle.cli.browser import redirect_file
from stelle.core.workspace import Workspace
from stelle.server.runtime import pid_alive, running_cli, running_server
from tests.serve_process import stop_serve


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace.init(tmp_path / "session-ws")
    settings = ws.load_settings()
    settings.secrets.backend = "env"  # CI has no keychain
    settings.save(ws.settings_file)
    return ws


@pytest.fixture
def server(workspace: Workspace) -> Iterator[subprocess.Popen[bytes]]:
    process = subprocess.Popen(
        [sys.executable, "-m", "stelle", "serve", "--no-browser", "-w", str(workspace.root)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 30
    while running_cli(workspace) is None:
        if process.poll() is not None or time.monotonic() > deadline:
            process.kill()
            pytest.fail("stelle serve didn't start")
        time.sleep(0.05)
    yield process
    stop_serve(process, workspace)


def test_stop_stops_the_server_gracefully(
    runner: CliRunner, workspace: Workspace, server: subprocess.Popen[bytes]
) -> None:
    # On Windows the venv's python.exe is a launcher, so the server is its child.
    info = running_server(workspace)
    assert info is not None
    result = runner.invoke(app, ["stop", "--workspace", str(workspace.root)])
    assert result.exit_code == 0, result.output
    assert f"process {info.pid}" in result.output
    assert server.wait(5) == 0
    assert not pid_alive(info.pid)
    assert running_server(workspace) is None
    assert not workspace.server_file.exists()
    assert not workspace.cli_file.exists()


def test_open_gives_a_link_that_works_once(
    runner: CliRunner,
    workspace: Workspace,
    server: subprocess.Popen[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr("stelle.cli.browser.webbrowser.open", fake_open)
    result = runner.invoke(app, ["open", "--workspace", str(workspace.root)])
    assert result.exit_code == 0, result.output
    assert "Opened Stelle" in result.output
    assert len(opened) == 1
    # The browser is given a private file, so the link never appears in its arguments.
    page = redirect_file(workspace)
    assert opened[0] == page.as_uri()
    assert "?login=" not in opened[0]
    if sys.platform != "win32":
        assert stat.S_IMODE(page.stat().st_mode) == 0o600
    found = re.search(r'url=([^"]+)"', page.read_text(encoding="utf-8"))
    assert found is not None
    url = html.unescape(found.group(1))
    assert "?login=" in url
    assert url not in result.output

    with httpx.Client(trust_env=False, follow_redirects=False) as http:
        first = http.get(url)
        assert first.status_code == 200
        assert any(name.startswith("stelle_ui_") for name in first.cookies)
        http.cookies.clear()
        assert http.get(url).status_code == 401


def test_open_without_a_browser_prints_the_link(
    runner: CliRunner,
    workspace: Workspace,
    server: subprocess.Popen[bytes],
) -> None:
    result = runner.invoke(app, ["open", "--no-browser", "--workspace", str(workspace.root)])
    assert result.exit_code == 0, result.output
    assert "?login=" in result.output
    assert "works once" in result.output


@pytest.mark.parametrize("command", ["stop", "open"])
def test_no_server_running(runner: CliRunner, workspace: Workspace, command: str) -> None:
    result = runner.invoke(app, [command, "--workspace", str(workspace.root)])
    assert result.exit_code == 1
    assert "No Stelle server is running" in result.output
    assert str(workspace.root) in result.output


def test_stop_ignores_a_stale_file(runner: CliRunner, workspace: Workspace) -> None:
    workspace.server_file.write_text(
        '{"port": 7240, "pid": 4194303, "mcp_token": "t", "started_at": "2026-01-01T00:00:00Z"}'
    )
    result = runner.invoke(app, ["stop", "--workspace", str(workspace.root)])
    assert result.exit_code == 1
    assert "No Stelle server is running" in result.output


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM fallback is POSIX only")
def test_stop_falls_back_to_sigterm_without_cli_file(
    runner: CliRunner, workspace: Workspace, server: subprocess.Popen[bytes]
) -> None:
    workspace.cli_file.unlink()
    result = runner.invoke(app, ["stop", "--workspace", str(workspace.root)])
    assert result.exit_code == 0, result.output
    assert server.wait(5) == 0
    assert not workspace.server_file.exists()


def test_status_reports_a_running_server(
    runner: CliRunner, workspace: Workspace, server: subprocess.Popen[bytes]
) -> None:
    info = running_server(workspace)
    assert info is not None
    result = runner.invoke(app, ["status", "--workspace", str(workspace.root)])
    assert result.exit_code == 0, result.output
    assert info.url in result.output
    assert f"process {info.pid}" in result.output
    as_json = runner.invoke(app, ["status", "--json", "--workspace", str(workspace.root)])
    assert '"answering": true' in as_json.output


def test_status_without_a_server(runner: CliRunner, workspace: Workspace) -> None:
    result = runner.invoke(app, ["status", "--workspace", str(workspace.root)])
    assert result.exit_code == 1
    assert "No Stelle server is running" in result.output
    assert "stelle serve" in result.output
