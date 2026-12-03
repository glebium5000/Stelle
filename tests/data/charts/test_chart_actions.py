"""The three chart actions through the dispatcher, as the UI, the CLI and an MCP client."""

import json
from pathlib import Path

import pytest

from stelle.core.actions import ActionClass
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus
from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.data.models import MCP_MAX_CHARS
from stelle.data.notebooks.document import Document
from tests.data.charts.conftest import TEMPLATES, MakeNotebook
from tests.data.charts.test_notebook import LINE
from tests.data.notebooks.conftest import cell, ok

MCP = "mcp:test"
ACTORS = ["ui", "cli", MCP]

ACTIONS = {
    "data_list_chart_templates": ("read", "never"),
    "data_apply_chart_template": ("write", "unless_allowed"),
    "data_save_chart_template": ("write", "unless_allowed"),
}


def pending(result: Completed | Pending) -> Pending:
    assert isinstance(result, Pending)
    return result


def test_registered_with_classes_and_descriptions_for_claude() -> None:
    by_name = {info.name: info for info in default_registry.describe()}
    for name, (action_class, approval) in ACTIONS.items():
        spec = default_registry.get(name)
        assert spec.action_class == ActionClass(action_class)
        assert by_name[name].needs_approval == approval
        assert len(spec.description) > 200, f"{name} needs a description for MCP clients"
    assert {n for n in default_registry.names() if "chart" in n} == set(ACTIONS)
    assert "Read-only" in default_registry.get("data_list_chart_templates").description
    for name in ("data_apply_chart_template", "data_save_chart_template"):
        assert "approval" in default_registry.get(name).description
    # Saving through the action is always to the workspace: there's no scope to pass.
    assert "scope" not in default_registry.get("data_save_chart_template").input_model.model_fields


@pytest.mark.parametrize("actor", ACTORS)
def test_listing_runs_without_asking(
    dispatcher: Dispatcher, charts_notebook: MakeNotebook, actor: str
) -> None:
    notebook = charts_notebook("waterfall")
    everything = ok(dispatcher.call("data_list_chart_templates", {}, actor))
    assert len(everything["templates"]) == len(TEMPLATES)
    ranked = ok(
        dispatcher.call(
            "data_list_chart_templates", {"notebook": notebook, "cell": "waterfall_rows"}, actor
        )
    )
    top = ranked["matches"][0]
    assert top["template"]["id"] == "waterfall" and top["fits"]
    assert {g["slot"]: g["column"] for g in top["guesses"]} == {
        "label": "line_item",
        "amount": "amount",
        "order": "line_no",
    }
    assert top["guesses"][1]["reason"] == "Amount: `amount`, a number, looks like an amount"
    assert [c["name"] for c in ranked["columns"]] == ["line_no", "line_item", "half", "amount"]
    assert dispatcher.approvals.list(ApprovalStatus.PENDING) == []


def test_an_mcp_listing_is_trimmed_to_what_a_model_needs(
    dispatcher: Dispatcher, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("sources_sinks")
    args = {"notebook": notebook, "cell": "sources_sinks_rows", "show_all": True}
    for_mcp = ok(dispatcher.call("data_list_chart_templates", args, MCP))
    for_ui = ok(dispatcher.call("data_list_chart_templates", args, "ui"))
    assert len(json.dumps(for_mcp)) < MCP_MAX_CHARS
    assert len(for_mcp["matches"]) == len(for_ui["matches"]) == len(TEMPLATES)
    assert all(m["template"]["notes"] is None for m in for_mcp["matches"])
    assert all(s["names"] == [] for m in for_mcp["matches"] for s in m["template"]["slots"])
    assert all(g["candidates"] == [] for m in for_mcp["matches"] for g in m["guesses"])
    assert any(g["candidates"] for m in for_ui["matches"] for g in m["guesses"])
    assert any(m["template"]["notes"] for m in for_ui["matches"])
    assert (
        len(json.dumps(ok(dispatcher.call("data_list_chart_templates", {}, MCP)))) < MCP_MAX_CHARS
    )


@pytest.mark.parametrize("actor", ["ui", "cli"])
def test_applying_from_the_app_or_the_cli_writes_straight_away(
    dispatcher: Dispatcher, workspace: Workspace, charts_notebook: MakeNotebook, actor: str
) -> None:
    notebook = charts_notebook("waterfall")
    path = workspace.notebooks / f"{notebook}.md"
    out = ok(
        dispatcher.call(
            "data_apply_chart_template",
            {"notebook": notebook, "cell": "waterfall_rows", "template": "waterfall"},
            actor,
        )
    )
    assert [c["id"] for c in out["cells"]] == ["waterfall_data", "waterfall"]
    assert out["path"] == f"notebooks/{notebook}.md"
    assert "```vega-lite {#waterfall data=waterfall_data}" in path.read_text(encoding="utf-8")
    # What the app and the CLI do isn't in the audit log unless the workspace asks for it.
    assert dispatcher.audit.read(AuditFilter(tool="data_apply_chart_template")) == []


def test_applying_from_mcp_waits_and_approving_adds_the_cells(
    dispatcher: Dispatcher, workspace: Workspace, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("waterfall")
    path = workspace.notebooks / f"{notebook}.md"
    before = path.read_bytes()
    args = {
        "notebook": notebook,
        "cell": "waterfall_rows",
        "template": "waterfall",
        "mapping": {"order": None},
        "chart": "bridge",
    }
    waiting = pending(dispatcher.call("data_apply_chart_template", args, MCP))
    assert (
        waiting.summary == f"Add the waterfall chart of cell waterfall_rows to notebook {notebook}"
    )
    assert path.read_bytes() == before
    [queued] = dispatcher.approvals.list(ApprovalStatus.PENDING)
    assert queued.action == "data_apply_chart_template"
    assert queued.args == {**args, "options": {}}

    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED
    assert approval.error is None and approval.result is not None
    assert [c["id"] for c in approval.result["cells"]] == ["bridge_data", "bridge"]  # type: ignore[index, union-attr]
    diff = str(approval.result["diff"])
    assert "+```sql {#bridge_data}" in diff and "+```vega-lite {#bridge data=bridge_data}" in diff
    after = path.read_bytes()
    assert after.startswith(before.rstrip(b"\n"))
    assert Document.from_bytes(after).to_bytes() == after
    entries = dispatcher.audit.read(AuditFilter(tool="data_apply_chart_template"))
    assert [e.result["status"] for e in entries] == ["pending", "ok"]
    assert entries[0].actor == MCP
    assert isinstance(entries[-1].approval, dict)
    assert entries[-1].approval["requested_by"] == MCP
    assert list(entries[-1].hashes) == [f"notebooks/{notebook}.md"]


def test_a_rejected_apply_changes_nothing(
    dispatcher: Dispatcher, workspace: Workspace, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("waterfall")
    path = workspace.notebooks / f"{notebook}.md"
    before = path.read_bytes()
    waiting = pending(
        dispatcher.call(
            "data_apply_chart_template",
            {"notebook": notebook, "cell": "waterfall_rows", "template": "waterfall"},
            MCP,
        )
    )
    dispatcher.reject(waiting.approval_id, "ui")
    assert path.read_bytes() == before


def test_a_write_allowance_lets_mcp_apply_and_save_without_asking(
    dispatcher: Dispatcher, charts_notebook: MakeNotebook
) -> None:
    chart = cell("vega-lite", LINE, "by_day", data="period_over_period_rows")
    notebook = charts_notebook("period_over_period", extra=chart)
    dispatcher.allowances.grant("write", "ui")
    applied = dispatcher.call(
        "data_apply_chart_template",
        {"notebook": notebook, "cell": "period_over_period_rows", "template": "running_balance"},
        MCP,
    )
    assert isinstance(applied, Completed)
    saved = dispatcher.call(
        "data_save_chart_template", {"notebook": notebook, "cell": "by_day", "name": "Daily"}, MCP
    )
    assert isinstance(saved, Completed)


@pytest.mark.parametrize("actor", ["ui", "cli"])
def test_saving_from_the_app_or_the_cli_writes_straight_away(
    dispatcher: Dispatcher, workspace: Workspace, charts_notebook: MakeNotebook, actor: str
) -> None:
    chart = cell("vega-lite", LINE, "by_day", data="period_over_period_rows")
    notebook = charts_notebook("period_over_period", extra=chart)
    out = ok(
        dispatcher.call(
            "data_save_chart_template",
            {"notebook": notebook, "cell": "by_day", "name": "Daily line", "group": "finance"},
            actor,
        )
    )
    assert out["id"] == "daily_line" and out["origin"] == "workspace" and not out["replaced"]
    assert (workspace.root / out["path"]).read_text(encoding="utf-8") == out["yaml"]
    listed = ok(dispatcher.call("data_list_chart_templates", {"group": "finance"}, actor))
    assert ("daily_line", "workspace") in [(t["id"], t["origin"]) for t in listed["templates"]]


def test_saving_from_mcp_waits_and_only_ever_goes_to_the_workspace(
    dispatcher: Dispatcher, workspace: Workspace, config_dir: Path, charts_notebook: MakeNotebook
) -> None:
    chart = cell("vega-lite", LINE, "by_day", data="period_over_period_rows")
    notebook = charts_notebook("period_over_period", extra=chart)
    args = {"notebook": notebook, "cell": "by_day", "name": "Daily line"}
    waiting = pending(dispatcher.call("data_save_chart_template", args, MCP))
    assert waiting.summary == (
        f"Save chart by_day of notebook {notebook} as the template 'Daily line'"
    )
    assert not workspace.chart_templates.exists()

    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.error is None and approval.result is not None
    assert approval.result["path"] == "charts/templates/daily_line.yaml"
    assert approval.result["origin"] == "workspace"
    assert (workspace.chart_templates / "daily_line.yaml").is_file()
    assert not config_dir.exists()
    entries = dispatcher.audit.read(AuditFilter(tool="data_save_chart_template"))
    assert [e.result["status"] for e in entries] == ["pending", "ok"]
    assert isinstance(entries[-1].approval, dict)
    assert entries[-1].approval["requested_by"] == MCP
    assert entries[-1].result == {"status": "ok", "template": "daily_line", "replaced": False}
    assert list(entries[-1].hashes) == ["charts/templates/daily_line.yaml"]

    # There is no way to ask for the user's config folder: a scope is dropped, not followed.
    sneaky = pending(
        dispatcher.call(
            "data_save_chart_template", {**args, "name": "Second", "scope": "user"}, MCP
        )
    )
    [queued] = dispatcher.approvals.list(ApprovalStatus.PENDING)
    assert "scope" not in queued.args
    result = dispatcher.approve(sneaky.approval_id, "ui").result
    assert result is not None and result["path"] == "charts/templates/second.yaml"
    assert not config_dir.exists()

    again = pending(dispatcher.call("data_save_chart_template", {**args, "replace": True}, MCP))
    assert again.summary.endswith(", replacing the one saved under that name")
    assert dispatcher.approve(again.approval_id, "ui").result["replaced"] is True  # type: ignore[index]


def test_errors_reach_the_caller_with_what_to_do_next(
    dispatcher: Dispatcher, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("waterfall")
    base = {"notebook": notebook, "cell": "waterfall_rows", "template": "waterfall"}
    for actor in ("ui", "cli"):
        with pytest.raises(StelleError) as err:
            dispatcher.call("data_apply_chart_template", {**base, "template": "nope"}, actor)
        assert err.value.code == "chart_template_not_found"
        assert "data_list_chart_templates" in err.value.message
    # From MCP the request waits, and the problem shows when it's approved.
    waiting = pending(
        dispatcher.call("data_apply_chart_template", {**base, "template": "candlestick"}, MCP)
    )
    refused = dispatcher.approve(waiting.approval_id, "ui")
    assert refused.error is not None and refused.error.code == "chart_template_mismatch"
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_list_chart_templates", {"notebook": "nope", "cell": "x"}, MCP)
    assert err.value.code == "notebook_not_found"
