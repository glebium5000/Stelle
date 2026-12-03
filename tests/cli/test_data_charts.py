"""`stelle data charts list`, with and without a running server."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import stelle.data  # registers the data actions
from stelle.cli import app
from stelle.cli import data as data_cli
from stelle.cli.common import ServerClient
from stelle.core.actions import registry as default_registry
from stelle.core.dispatcher import Completed, Dispatcher
from stelle.core.secrets import KeyringStore, Secrets
from stelle.core.workspace import Workspace
from stelle.data.charts.store import builtin_templates
from stelle.data.engine import close_all
from stelle.server.app import create_app
from stelle.server.auth import Credentials
from stelle.server.runtime import CliInfo
from tests.cli.conftest import plain
from tests.core.helpers import InMemoryKeyring

assert stelle.data.actions

NOTEBOOK = (
    "```sql {#sales}\n"
    "select (date '2026-01-01' + range::integer) as order_date,\n"
    "  (range * 10.5)::double as revenue\n"
    "from range(40)\n"
    "```\n\n"
    "```sql {#names}\nselect 'a' as name\n```\n"
)


@pytest.fixture(autouse=True)
def _close_engines() -> Iterator[None]:
    yield
    close_all()


@pytest.fixture
def data_dispatcher(workspace: Workspace) -> Dispatcher:
    """A dispatcher with the real actions, and a notebook whose cells have run."""
    made = Dispatcher(
        workspace, secrets=Secrets(KeyringStore(InMemoryKeyring())), registry=default_registry
    )
    (workspace.notebooks / "sales.md").write_text(NOTEBOOK, encoding="utf-8")
    ran = made.call("data_run_notebook_cell", {"notebook": "sales", "scope": "all"}, "ui")
    assert isinstance(ran, Completed) and ran.output["status"] == "done"
    return made


@pytest.fixture
def local(data_dispatcher: Dispatcher, monkeypatch: pytest.MonkeyPatch) -> Dispatcher:
    """No server is running, and the CLI's own dispatcher is the test one."""

    def make(ws: Workspace, passphrase: str | None) -> Dispatcher:
        return data_dispatcher

    monkeypatch.setattr(data_cli, "make_dispatcher", make)
    return data_dispatcher


def run(runner: CliRunner, ws: Workspace, *args: str) -> Any:
    return runner.invoke(app, ["data", "charts", "list", *args, "--workspace", str(ws.root)])


def test_lists_every_template_by_group(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    result = run(runner, workspace)
    assert result.exit_code == 0, result.output
    lines = plain(result.stdout).splitlines()
    assert [line for line in lines if not line.startswith(" ")] == [
        "Fraud and AML",
        "Product and games",
        "Finance",
        "General",
    ]
    at = lines.index("  waterfall           Waterfall")
    assert lines[at + 1].strip() == "Which items add to the total and which take away from it?"
    assert lines[at + 2].strip() == (
        "Needs label (nominal), amount (quantitative), order (ordinal, optional)."
    )
    needs = [line for line in lines if line.strip().startswith("Needs ")]
    assert len(needs) == len(builtin_templates())

    finance = run(runner, workspace, "--group", "finance")
    assert plain(finance.stdout).splitlines()[0] == "Finance"
    assert "Fraud and AML" not in finance.stdout
    as_json = json.loads(run(runner, workspace, "--group", "finance", "--json").stdout)
    assert [t["id"] for t in as_json["templates"]] == [
        "candlestick",
        "period_over_period",
        "running_balance",
        "waterfall",
    ]


def test_ranks_the_templates_for_a_cell(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    result = run(runner, workspace, "--for", "sales#sales")
    assert result.exit_code == 0, result.output
    lines = plain(result.stdout).splitlines()
    assert lines[0] == "Templates that fit sales#sales, best first:"
    assert lines[1] == "  period_over_period  Period over period"
    assert lines[2].strip() == "time: order_date, value: revenue"
    assert "candlestick" not in result.stdout and "Don't fit:" not in result.stdout

    everything = plain(run(runner, workspace, "--for", "sales#sales", "--all").stdout)
    assert "Don't fit:" in everything
    assert "  candlestick  Candlestick: nothing fits high, low, close" in everything
    as_json = json.loads(run(runner, workspace, "--for", "sales#sales", "--json").stdout)
    assert as_json["matches"][0]["template"]["id"] == "period_over_period"
    assert [c["name"] for c in as_json["columns"]] == ["order_date", "revenue"]


def test_says_when_nothing_fits_and_marks_your_own_templates(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    saved = workspace.chart_templates
    saved.mkdir(parents=True)
    (saved / "name_list.yaml").write_text(
        "id: name_list\nname: Name list\ngroup: general\nquestion: Which names?\n"
        "slots:\n- name: label\n  kind: nominal\n"
        "spec:\n  mark: tick\n  encoding:\n    y:\n      field: '{{label|field}}'\n",
        encoding="utf-8",
    )
    (saved / "broken.yaml").write_text("id: [", encoding="utf-8")
    result = run(runner, workspace, "--for", "sales#names")
    assert result.exit_code == 0, result.output
    assert "  name_list  Name list  (yours, workspace)" in plain(result.stdout)
    assert "Skipped charts/templates/broken.yaml: This template was skipped" in plain(result.stderr)

    (saved / "name_list.yaml").unlink()
    nothing = plain(run(runner, workspace, "--for", "sales#names").stdout)
    assert nothing.splitlines()[:2] == [
        "No template fits sales#names.",
        "Add --all to see what each template is missing.",
    ]


def test_errors_are_one_line_and_say_what_to_do(
    runner: CliRunner, workspace: Workspace, local: Dispatcher
) -> None:
    for args, says in [
        (["--for", "sales"], "Write --for as <notebook>#<cell>, such as sales#monthly_totals."),
        (["--for", "nope#sales"], "nope"),
        (["--for", "sales#nope"], "nope"),
        (["--group", "sports"], "There's no group called sports."),
        (["--all"], "--all goes with --for"),
    ]:
        result = run(runner, workspace, *args)
        assert result.exit_code == 1, result.output
        error = plain(result.stderr).strip()
        assert error.startswith("Error: ") and says in error
        assert "Traceback" not in result.output


def test_goes_through_the_running_server(
    runner: CliRunner,
    workspace: Workspace,
    data_dispatcher: Dispatcher,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    credentials = Credentials()
    static = tmp_path / "static"
    static.mkdir()
    server_app = create_app(
        workspace,
        data_dispatcher.settings,
        data_dispatcher,
        credentials=credentials,
        port=7240,
        static_dir=static,
    )
    info = CliInfo(port=7240, pid=1, cli_token=credentials.cli_token)

    def client(given: CliInfo) -> ServerClient:
        assert given is info
        made = ServerClient(given)
        made._http = TestClient(  # pyright: ignore[reportAttributeAccessIssue, reportPrivateUsage]
            server_app,
            base_url="http://127.0.0.1:7240",
            headers={"Authorization": f"Bearer {credentials.cli_token}"},
        )
        return made

    def no_local_dispatcher(ws: Workspace, passphrase: str | None) -> Dispatcher:
        raise AssertionError("the running server should have been used")

    def running(ws: Workspace) -> CliInfo:
        return info

    monkeypatch.setattr(data_cli, "running_cli", running)
    monkeypatch.setattr(data_cli, "ServerClient", client)
    monkeypatch.setattr(data_cli, "make_dispatcher", no_local_dispatcher)

    result = run(runner, workspace, "--for", "sales#sales")
    assert result.exit_code == 0, result.output
    assert "  period_over_period  Period over period" in plain(result.stdout)
    missing = run(runner, workspace, "--for", "sales#nope")
    assert missing.exit_code == 1
    assert "nope" in plain(missing.stderr)
