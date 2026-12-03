"""Stop a real `stelle serve` that a test started in another process."""

import subprocess

from typer.testing import CliRunner

from stelle.cli import app
from stelle.core.workspace import Workspace


def stop_serve(process: subprocess.Popen[bytes], workspace: Workspace) -> None:
    """Stop the server as a person would, with `stelle stop`, then make sure it has gone.

    On Windows `sys.executable` in a virtual environment is a launcher that starts
    the real Python as a child, so signalling `process` itself wouldn't reach the
    server, and Popen can't send SIGINT there anyway.
    """
    if process.poll() is not None:
        return
    CliRunner().invoke(app, ["stop", "--workspace", str(workspace.root)])
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(10)
