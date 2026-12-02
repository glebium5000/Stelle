"""The notebook actions through the dispatcher, as the UI and an MCP client call them."""

from pathlib import Path
from typing import Any

import pytest

from stelle.core.actions import ActionClass
from stelle.core.actions import registry as default_registry
from stelle.core.approvals import ApprovalStatus
from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.data.models import MCP_MAX_CHARS
from stelle.data.notebooks.models import EditNotebookIn, InsertCell
from stelle.data.notebooks.runtime import NotebookManager
from tests.data.notebooks.conftest import WriteNotebook, cell, ok

MCP = "mcp:test"

ACTIONS = {
    "data_list_notebooks": "read",
    "data_read_notebook": "read",
    "data_propose_cell": "write",
    "data_propose_python_cell": "destructive",
    "data_run_notebook_cell": "write",
    "data_run_python_cell": "destructive",
}

NOTEBOOK = (
    "# Revenue\n\nMonthly totals.\n\n"
    + cell("sql", "select 1 as month, 100 as revenue", "monthly_revenue")
    + cell("sql", "select sum(revenue) as total from monthly_revenue", "total")
    + cell("python", 'print("hello from python")', "greeting")
)


def cells(out: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for c in out["cells"] if c["id"]}


def pending(result: Completed | Pending) -> Pending:
    assert isinstance(result, Pending)
    return result


def test_registered_with_classes_and_descriptions() -> None:
    for name, klass in ACTIONS.items():
        spec = default_registry.get(name)
        assert spec.action_class == ActionClass(klass)
        assert len(spec.description) > 150, f"{name} needs a description for MCP clients"
    notebook_actions = {n for n in default_registry.names() if "notebook" in n or "cell" in n}
    assert notebook_actions == set(ACTIONS)


def test_python_actions_always_ask() -> None:
    by_name = {info.name: info for info in default_registry.describe()}
    assert by_name["data_run_python_cell"].needs_approval == "always"
    assert by_name["data_propose_python_cell"].needs_approval == "always"
    assert by_name["data_run_notebook_cell"].needs_approval == "unless_allowed"
    assert by_name["data_propose_cell"].needs_approval == "unless_allowed"
    assert by_name["data_read_notebook"].needs_approval == "never"


# Reading


def test_list_and_read_need_no_approval(
    dispatcher: Dispatcher, write_notebook: WriteNotebook, workspace: Workspace
) -> None:
    write_notebook("revenue", NOTEBOOK)
    write_notebook("empty", "")
    (workspace.notebooks / "notes.txt").write_text("not a notebook", encoding="utf-8")
    (workspace.notebooks / ".hidden.md").write_text("hidden", encoding="utf-8")

    listed = ok(dispatcher.call("data_list_notebooks", {}, MCP))
    assert [(n["name"], n["cells"]) for n in listed["notebooks"]] == [("empty", 0), ("revenue", 3)]
    assert listed["notebooks"][1]["path"] == "notebooks/revenue.md"

    read = ok(dispatcher.call("data_read_notebook", {"notebook": "revenue"}, MCP))
    assert [c["kind"] for c in read["cells"]] == ["prose", "sql", "sql", "python"]
    assert read["cells"][0]["source"] == "# Revenue\n\nMonthly totals."
    assert read["sql_schema"] == "nb_revenue"
    total = cells(read)["total"]
    assert total["source"] == "select sum(revenue) as total from monthly_revenue"
    assert total["state"] == "stale"
    assert [r["label"] for r in total["reads"]] == ["monthly_revenue"]
    assert total["output"] is None


def test_read_gives_cached_output_summaries(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    ok(dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "scope": "all"}, "ui"))
    read = cells(ok(dispatcher.call("data_read_notebook", {"notebook": "revenue"}, MCP)))
    monthly = read["monthly_revenue"]["output"]
    assert monthly["row_count"] == 1
    assert monthly["columns"] == [
        {"name": "month", "type": "INTEGER"},
        {"name": "revenue", "type": "INTEGER"},
    ]
    assert monthly["preview"] == [[1, 100]]
    assert read["greeting"]["output"]["text"] == "hello from python\n"
    # The UI pages through rows itself, so it gets no preview.
    ui = cells(ok(dispatcher.call("data_read_notebook", {"notebook": "revenue"}, "ui")))
    assert ui["monthly_revenue"]["output"]["preview"] is None


def test_read_stays_under_the_cap_for_mcp(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    long_sql = "select 1 -- " + "x" * 9_000
    write_notebook("long", "".join(cell("sql", long_sql, f"c{i}") for i in range(8)))
    out = ok(dispatcher.call("data_read_notebook", {"notebook": "long"}, MCP))
    assert len(str(out)) < MCP_MAX_CHARS * 1.2
    assert out["note"] and "cut" in out["note"]
    full = ok(dispatcher.call("data_read_notebook", {"notebook": "long"}, "ui"))
    assert full["cells"][0]["source"] == long_sql


def test_unknown_notebook_and_bad_names(dispatcher: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_read_notebook", {"notebook": "nope"}, MCP)
    assert err.value.code == "notebook_not_found"
    for name in ("../secrets", "a/b", ".hidden", "trailing."):
        with pytest.raises(StelleError) as err:
            dispatcher.call("data_read_notebook", {"notebook": name}, MCP)
        assert err.value.code == "invalid_notebook_name"


# Proposing


def test_proposal_waits_for_approval_and_approving_writes_the_file(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    path = write_notebook("revenue", NOTEBOOK)
    args = {
        "notebook": "revenue",
        "cell": "top_month",
        "language": "sql",
        "source": "select * from monthly_revenue order by revenue desc limit 1",
        "after": "monthly_revenue",
    }
    waiting = pending(dispatcher.call("data_propose_cell", args, MCP))
    assert waiting.summary == "Add or change SQL cell top_month in notebook revenue"
    assert path.read_text(encoding="utf-8") == NOTEBOOK

    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.status == ApprovalStatus.APPROVED
    assert approval.result is not None
    assert approval.result["change"] == "added"
    assert approval.result["cell"] == "top_month"
    diff = str(approval.result["diff"])
    assert "+```sql {#top_month}" in diff
    assert "+select * from monthly_revenue order by revenue desc limit 1" in diff
    assert not any(
        line.startswith("-") and not line.startswith("---") for line in diff.splitlines()
    )

    text = path.read_text(encoding="utf-8")
    added = (
        "```sql {#top_month}\nselect * from monthly_revenue order by revenue desc limit 1\n```\n"
    )
    assert text == NOTEBOOK.replace("```sql {#total}", added + "\n```sql {#total}")
    entries = dispatcher.audit.read(AuditFilter(tool="data_propose_cell"))
    assert [e.result["status"] for e in entries] == ["pending", "ok"]
    assert list(entries[-1].hashes) == ["notebooks/revenue.md"]


def test_rejected_proposal_changes_nothing(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    path = write_notebook("revenue", NOTEBOOK)
    args = {"notebook": "revenue", "cell": "total", "language": "sql", "source": "select 0"}
    waiting = pending(dispatcher.call("data_propose_cell", args, MCP))
    dispatcher.reject(waiting.approval_id, "ui")
    assert path.read_text(encoding="utf-8") == NOTEBOOK


def test_changing_a_cell_touches_only_its_lines(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    crlf = NOTEBOOK.replace("\n", "\r\n")
    path = write_notebook("revenue", crlf)
    args = {
        "notebook": "revenue",
        "cell": "total",
        "language": "sql",
        "source": "select sum(revenue) as total,\n  count(*) as months\nfrom monthly_revenue",
    }
    out = ok(dispatcher.call("data_propose_cell", args, "ui"))
    assert out["change"] == "changed"
    expected = crlf.replace(
        "select sum(revenue) as total from monthly_revenue",
        "select sum(revenue) as total,\r\n  count(*) as months\r\nfrom monthly_revenue",
    )
    assert path.read_bytes() == expected.encode("utf-8")
    removed = [line for line in out["diff"].splitlines()[2:] if line.startswith("-")]
    assert removed == ["-select sum(revenue) as total from monthly_revenue"]
    again = ok(dispatcher.call("data_propose_cell", args, "ui"))
    assert again["change"] == "unchanged"
    assert again["diff"] == ""


def test_proposal_can_create_a_notebook_add_prose_and_a_chart(
    dispatcher: Dispatcher, workspace: Workspace
) -> None:
    first = ok(
        dispatcher.call(
            "data_propose_cell",
            {"notebook": "fresh", "language": "sql", "source": "select 1 as x"},
            "ui",
        )
    )
    assert first["created_notebook"] is True
    assert first["cell"] == "cell_1"
    assert first["diff"].startswith("--- /dev/null")
    ok(
        dispatcher.call(
            "data_propose_cell",
            {"notebook": "fresh", "language": "markdown", "source": "A note about x."},
            "ui",
        )
    )
    ok(
        dispatcher.call(
            "data_propose_cell",
            {
                "notebook": "fresh",
                "cell": "x_chart",
                "language": "vega-lite",
                "source": '{"mark": "bar"}',
                "data": "cell_1",
            },
            "ui",
        )
    )
    assert (workspace.notebooks / "fresh.md").read_text(encoding="utf-8") == (
        "# fresh\n\n"
        "```sql {#cell_1}\nselect 1 as x\n```\n\n"
        "A note about x.\n\n"
        '```vega-lite {#x_chart data=cell_1}\n{"mark": "bar"}\n```\n'
    )


def test_proposal_errors(dispatcher: Dispatcher, write_notebook: WriteNotebook) -> None:
    write_notebook("revenue", NOTEBOOK)
    cases: list[tuple[dict[str, Any], str]] = [
        ({"cell": "bad id", "language": "sql", "source": "select 1"}, "invalid_cell"),
        ({"cell": "x", "language": "sql", "source": "select 1", "after": "nope"}, "cell_not_found"),
        ({"language": "markdown", "source": "  "}, "invalid_cell"),
        # A Python cell can't be changed, or turned into SQL, through the write-class action.
        ({"cell": "greeting", "language": "sql", "source": "select 1"}, "invalid_cell"),
    ]
    for extra, code in cases:
        with pytest.raises(StelleError) as err:
            dispatcher.call("data_propose_cell", {"notebook": "revenue", **extra}, "ui")
        assert err.value.code == code
    with pytest.raises(StelleError) as err:
        dispatcher.call(
            "data_propose_cell",
            {"notebook": "revenue", "language": "python", "source": "1"},
            "ui",
        )
    assert err.value.code == "invalid_arguments"
    with pytest.raises(StelleError) as err:
        dispatcher.call(
            "data_propose_python_cell",
            {"notebook": "revenue", "cell": "total", "source": "1"},
            "ui",
        )
    assert err.value.code == "invalid_cell"


def test_python_proposal_always_asks_even_with_write_allowed(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    path = write_notebook("revenue", NOTEBOOK)
    dispatcher.allowances.grant("write", "ui")
    sql = {"notebook": "revenue", "cell": "extra", "language": "sql", "source": "select 2"}
    assert isinstance(dispatcher.call("data_propose_cell", sql, MCP), Completed)

    python = {"notebook": "revenue", "cell": "helper", "source": "import os\nos.listdir('.')"}
    waiting = pending(dispatcher.call("data_propose_python_cell", python, MCP))
    assert "helper" not in path.read_text(encoding="utf-8")
    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.result is not None
    assert "+```python {#helper}" in str(approval.result["diff"])
    assert "```python {#helper}\nimport os\nos.listdir('.')\n```" in path.read_text(
        encoding="utf-8"
    )


def test_proposal_and_unsaved_edits_in_the_ui(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    args = {"notebook": "revenue", "cell": "extra", "language": "sql", "source": "select 2"}

    # With nothing unsaved, the open copy just picks the change up.
    session = manager.session("revenue")
    version = session.version
    out = ok(dispatcher.call("data_propose_cell", args, "ui"))
    assert out["note"] is None
    assert session.version == version + 1
    assert session.doc.cell_by_id("extra") is not None
    assert not session.unsaved

    # With unsaved edits, nothing is lost and the user is asked which to keep.
    session.edit(
        EditNotebookIn(ops=[InsertCell(op="insert", kind="sql", source="select 3", id="mine")])
    )
    out = ok(dispatcher.call("data_propose_cell", {**args, "source": "select 22"}, "ui"))
    assert "unsaved edits" in out["note"]
    view = session.view()
    assert view.conflict and view.unsaved
    assert session.doc.cell_by_id("mine") is not None
    with pytest.raises(StelleError) as err:
        session.save()
    assert err.value.code == "notebook_changed"


# Running


def test_run_sql_cell_after_approval(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    waiting = pending(
        dispatcher.call(
            "data_run_notebook_cell", {"notebook": "revenue", "cell": "monthly_revenue"}, MCP
        )
    )
    assert waiting.summary == (
        "Run cell monthly_revenue in notebook revenue, and the SQL cells that read it"
    )
    assert manager.sql.views("nb_revenue") == {}

    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.error is None
    assert approval.result is not None
    assert approval.result["status"] == "done"
    assert approval.result["ran"] == ["monthly_revenue", "total"]
    ran = {c["id"]: c for c in approval.result["cells"]}  # type: ignore[index, union-attr]
    assert ran["total"]["state"] == "fresh"
    assert ran["total"]["output"]["preview"] == [["100"]]
    assert set(manager.sql.views("nb_revenue")) == {"monthly_revenue", "total"}

    assert dispatcher.approval_status(waiting.approval_id).status == ApprovalStatus.APPROVED
    entries = dispatcher.audit.read(AuditFilter(tool="data_run_notebook_cell"))
    assert entries[-1].result == {
        "status": "done",
        "notebook": "revenue",
        "cells": 2,
        "failed": 0,
    }


def test_write_allowance_lets_sql_cells_run_but_never_python(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    dispatcher.allowances.grant("write", "ui")
    out = ok(
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "total"}, MCP)
    )
    assert out["status"] == "done"
    assert out["ran"] == ["total"]

    # The write-class action refuses Python cells outright.
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "greeting"}, MCP)
    assert err.value.code == "cell_not_runnable"
    assert "data_run_python_cell" in err.value.message

    # Without the allowance the request waits like any write, and approving it runs nothing.
    dispatcher.allowances.revoke("write", "ui")
    asked = pending(
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "greeting"}, MCP)
    )
    refused = dispatcher.approve(asked.approval_id, "ui")
    assert refused.error is not None
    assert refused.error.code == "cell_not_runnable"
    read = cells(ok(dispatcher.call("data_read_notebook", {"notebook": "revenue"}, MCP)))
    assert read["greeting"]["output"] is None
    dispatcher.allowances.grant("write", "ui")

    # The destructive one always waits.
    waiting = pending(
        dispatcher.call("data_run_python_cell", {"notebook": "revenue", "cell": "greeting"}, MCP)
    )
    assert waiting.summary == "Run Python cell greeting in notebook revenue"
    read = cells(ok(dispatcher.call("data_read_notebook", {"notebook": "revenue"}, MCP)))
    assert read["greeting"]["output"] is None

    approval = dispatcher.approve(waiting.approval_id, "ui")
    assert approval.result is not None
    assert approval.result["status"] == "done"
    ran = approval.result["cells"][0]  # type: ignore[index]
    assert ran["output"]["text"] == "hello from python\n"  # type: ignore[index, call-overload]
    with pytest.raises(StelleError) as err:
        dispatcher.allowances.grant("destructive", "ui")
    assert err.value.code == "allowance_not_permitted"


def test_mcp_runs_one_cell_at_a_time_and_only_saved_notebooks(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    dispatcher.allowances.grant("write", "ui")
    for scope in ("all", "below"):
        with pytest.raises(StelleError) as err:
            dispatcher.call(
                "data_run_notebook_cell",
                {"notebook": "revenue", "cell": "monthly_revenue", "scope": scope},
                MCP,
            )
        assert err.value.code == "cell_not_runnable"
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "nope"}, MCP)
    assert err.value.code == "cell_not_found"

    session = manager.session("revenue")
    session.edit(
        EditNotebookIn(ops=[InsertCell(op="insert", kind="sql", source="select 3", id="mine")])
    )
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "total"}, MCP)
    assert err.value.code == "notebook_unsaved"
    # The user's own run uses the open copy.
    out = ok(
        dispatcher.call("data_run_notebook_cell", {"notebook": "revenue", "cell": "mine"}, "ui")
    )
    assert out["ran"] == ["mine"]


def test_run_python_cell_action_checks_the_kind(
    dispatcher: Dispatcher, write_notebook: WriteNotebook
) -> None:
    write_notebook("revenue", NOTEBOOK)
    with pytest.raises(StelleError) as err:
        dispatcher.call("data_run_python_cell", {"notebook": "revenue", "cell": "total"}, "ui")
    assert err.value.code == "cell_not_runnable"
    out = ok(
        dispatcher.call("data_run_python_cell", {"notebook": "revenue", "cell": "greeting"}, "ui")
    )
    assert out["status"] == "done"


def test_slow_run_returns_running_and_the_notebook_shows_it(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    slow = "select count(*) from range(200000) a, range(200000) b where (a.range * b.range) % 7 = 3"
    write_notebook("slow", cell("sql", slow, "slow"))
    out = ok(
        dispatcher.call(
            "data_run_notebook_cell",
            {"notebook": "slow", "cell": "slow", "wait_seconds": 0.2},
            "ui",
        )
    )
    assert out["status"] == "running"
    assert "data_read_notebook" in out["note"]
    read = cells(ok(dispatcher.call("data_read_notebook", {"notebook": "slow"}, MCP)))
    assert read["slow"]["state"] == "running"
    manager.session("slow").cancel()


def test_cell_sources_with_a_secret_are_redacted_for_every_caller(
    dispatcher: Dispatcher, write_notebook: WriteNotebook, tmp_path: Path
) -> None:
    from tests.core.helpers import SECRET_NAME, SECRET_VALUE

    dispatcher.secrets.resolve(f"secret:{SECRET_NAME}")
    write_notebook("leaky", cell("sql", f"select '{SECRET_VALUE}' as password", "leak"))
    ok(dispatcher.call("data_run_notebook_cell", {"notebook": "leaky", "scope": "all"}, "ui"))
    for actor in ("ui", MCP):
        out = ok(dispatcher.call("data_read_notebook", {"notebook": "leaky"}, actor))
        assert SECRET_VALUE not in str(out)
    audit = dispatcher.workspace.audit_file.read_text(encoding="utf-8")
    assert SECRET_VALUE not in audit
