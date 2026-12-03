"""`stelle data`: list the chart templates, for everything or for one notebook cell.

Listing goes through the running server when there is one, so it sees the
notebook as the web UI has it open. Otherwise it runs here, from the cell's
cached output. Either way it goes through the dispatcher as `cli`.
"""

from typing import Annotated

import typer
from pydantic import JsonValue

from stelle.cli.common import (
    HERE,
    JsonOption,
    ServerClient,
    WorkspaceOption,
    echo,
    fail,
    handle_errors,
    open_workspace,
    passphrase_for,
    print_json,
)
from stelle.core.dispatcher import Completed, Dispatcher
from stelle.core.workspace import Workspace
from stelle.server.runtime import open_dispatcher, running_cli

app = typer.Typer(help="Work with the data workbench from the command line.")
charts_app = typer.Typer(help="Chart templates: ready-made charts that fit a result.")
app.add_typer(charts_app, name="charts")

GROUPS = ["fraud", "product", "finance", "general"]


def _require_extra() -> None:
    try:
        import stelle.data  # noqa: F401  # pyright: ignore[reportUnusedImport]
    except ImportError:
        fail("The data workbench isn't installed. Install it with `uv sync --extra data`.")


def make_dispatcher(workspace: Workspace, passphrase: str | None) -> Dispatcher:
    """The dispatcher used when no server is running. Tests replace it."""
    return open_dispatcher(workspace, passphrase)


def _call(workspace: Workspace, action: str, args: dict[str, JsonValue]) -> dict[str, JsonValue]:
    info = running_cli(workspace)
    if info is not None:
        client = ServerClient(info)
        try:
            result = client.request("POST", f"/api/actions/{action}", json=args)
        finally:
            client.close()
        output: dict[str, JsonValue] = result["output"]
        return output
    from stelle.data.engine import close_engine

    dispatcher = make_dispatcher(workspace, passphrase_for(workspace.load_settings()))
    try:
        done = dispatcher.call(action, args, "cli")
        assert isinstance(done, Completed)  # only MCP callers are made to wait
        return done.output
    finally:
        close_engine(workspace)


def _target(value: str) -> tuple[str, str]:
    notebook, sep, cell = value.rpartition("#")
    if not sep or not notebook.strip() or not cell.strip():
        fail("Write --for as <notebook>#<cell>, such as sales#monthly_totals.")
    return notebook.strip(), cell.strip()


@charts_app.command("list")
@handle_errors
def list_command(
    target: Annotated[
        str | None,
        typer.Option(
            "--for",
            help="Rank the templates for one cell's result, as <notebook>#<cell>. "
            "The cell has to have run.",
        ),
    ] = None,
    group: Annotated[
        str | None, typer.Option("--group", help=f"Only one group: {', '.join(GROUPS)}.")
    ] = None,
    show_all: Annotated[
        bool,
        typer.Option("--all", help="With --for: also list the templates that don't fit, and why."),
    ] = False,
    workspace: WorkspaceOption = HERE,
    as_json: JsonOption = False,
) -> None:
    """List the chart templates, or the ones that fit a notebook cell."""
    ws = open_workspace(workspace)
    _require_extra()
    from stelle.data.charts.models import GROUP_LABELS, ListChartTemplatesOut, TemplateInfo

    if group is not None and group not in GROUPS:
        fail(f"There's no group called {group}. The groups are {', '.join(GROUPS)}.")
    if show_all and target is None:
        fail("--all goes with --for: without a cell, every template is listed anyway.")
    args: dict[str, JsonValue] = {"group": group}
    if target is not None:
        notebook, cell = _target(target)
        args.update({"notebook": notebook, "cell": cell, "show_all": show_all})
    out = ListChartTemplatesOut.model_validate(_call(ws, "data_list_chart_templates", args))
    if as_json:
        print_json(out)
        return

    def mark(info: TemplateInfo) -> str:
        return "" if info.origin == "builtin" else f"  (yours, {info.origin})"

    if target is None:
        width = max((len(t.id) for t in out.templates), default=0)
        for key, label in GROUP_LABELS.items():
            listed = [t for t in out.templates if t.group == key]
            if not listed:
                continue
            echo(label)
            for info in listed:
                slots = ", ".join(
                    f"{s.name} ({s.kind}{'' if s.required else ', optional'})" for s in info.slots
                )
                pad = " " * width
                echo(f"  {info.id.ljust(width)}  {info.name}{mark(info)}")
                echo(f"  {pad}  {info.question}")
                echo(f"  {pad}  Needs {slots}.")
        if not out.templates:
            echo("There are no chart templates in this group.")
    else:
        fitting = [m for m in out.matches if m.fits]
        if fitting:
            echo(f"Templates that fit {target}, best first:")
        else:
            echo(f"No template fits {target}.")
        for found in fitting:
            columns = ", ".join(f"{g.slot}: {g.column}" for g in found.guesses if g.column)
            echo(f"  {found.template.id}  {found.template.name}{mark(found.template)}")
            echo(f"      {columns}")
        rest = [m for m in out.matches if not m.fits]
        if rest:
            echo("Don't fit:")
        for found in rest:
            why = found.blocked or "nothing fits " + ", ".join(found.missing)
            echo(f"  {found.template.id}  {found.template.name}: {why}")
        if not fitting and not show_all:
            echo("Add --all to see what each template is missing.")
    for problem in out.problems:
        echo(f"Skipped {problem.path}: {problem.message}", err=True)
