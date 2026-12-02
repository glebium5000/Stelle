"""A known secret must never appear in the CLI's output.

Uses the actions from `tests.core.helpers` that leak the secret on purpose.
"""

import pytest
from typer.testing import CliRunner

from stelle.cli import app
from stelle.core.dispatcher import Dispatcher, Pending
from stelle.core.workspace import Workspace
from tests.core.helpers import SECRET_NAME, SECRET_VALUE

REF = f"secret:{SECRET_NAME}"


@pytest.mark.usefixtures("at_terminal")
def test_secret_never_in_cli_output(workspace: Workspace, dispatcher: Dispatcher) -> None:
    runner = CliRunner()
    ws = ["--workspace", str(workspace.root)]
    outputs: list[str] = []

    def run(*args: str, input: str | None = None) -> None:
        result = runner.invoke(app, [*args, *ws], input=input)
        outputs.append(result.stdout + result.stderr)

    ids: list[str] = []
    for args in (
        {"host": "db.local", "password": SECRET_VALUE},
        {"host": "db.local", "password": REF},
    ):
        for name in ("db_write", "db_connect", "db_drop", "db_fail"):
            result = dispatcher.call(name, args, "mcp:claude")
            assert isinstance(result, Pending)
            ids.append(result.approval_id)

    for flags in ([], ["--json"]):
        run("approvals", "list", *flags)
        for approval_id in ids:
            run("approvals", "show", approval_id, *flags)
    # ids: db_write, db_connect, db_drop, db_fail by value, then the same by reference.
    approve = [ids[i] for i in (0, 3, 5, 6, 7)]
    for approval_id in approve:
        run("approvals", "approve", approval_id, input="y\n")
    for approval_id in set(ids) - set(approve):
        run("approvals", "reject", approval_id, "--json")
    for flags in ([], ["--json"]):
        run("approvals", "list", "--status", "all", *flags)
        run("audit", "show", *flags)
        for approval_id in ids:
            run("approvals", "show", approval_id, *flags)

    assert len(outputs) > 40
    assert any("Approved" in text for text in outputs)
    assert any("failed" in text for text in outputs)
    for text in outputs:
        assert SECRET_VALUE not in text, text
