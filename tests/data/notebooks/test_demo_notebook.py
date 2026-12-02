"""The demo notebook in examples/demo runs top to bottom on the transactions fixture."""

import shutil
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.notebooks.document import Document
from stelle.data.notebooks.models import EditNotebookIn, SetSource
from stelle.data.notebooks.runtime import NotebookManager, NotebookSession
from tests.data.notebooks.conftest import by_id, states

DEMO = Path(__file__).parents[3] / "examples" / "demo" / "notebooks" / "demo.md"


@pytest.fixture
def session(loaded: Dispatcher, manager: NotebookManager, workspace: Workspace) -> NotebookSession:
    shutil.copy(DEMO, workspace.notebooks / "demo.md")
    return manager.session("demo")


def finished(session: NotebookSession) -> dict[str, object]:
    return {c.id: c.output.finished_at for c in session.view().cells if c.id and c.output}


def rows(session: NotebookSession, cell_id: str) -> list[dict[str, object]]:
    output = by_id(session.view(), cell_id).output
    assert output is not None
    page = session.cache.page(output.key, 0, 100)
    assert page is not None
    return page.to_pylist()


def test_demo_file_round_trips() -> None:
    data = DEMO.read_bytes()
    assert Document.from_bytes(data).to_bytes() == data


def test_demo_runs_from_top_to_bottom(session: NotebookSession) -> None:
    ticket = session.run(None, "all", mcp=False)
    assert ticket.done.wait(120)
    assert ticket.labels == [
        "card_payments",
        "monthly_totals",
        "weekly_counts",
        "burst_week",
        "top_customers",
        "top_share",
        "planted",
    ]
    view = session.view()
    assert set(states(view).values()) == {"fresh"}
    assert all(c.error is None for c in view.cells)

    assert len(rows(session, "monthly_totals")) == 12
    burst = rows(session, "burst_week")[0]
    assert str(burst["week"]) == "2026-03-02"
    assert float(str(burst["times_a_normal_week"])) > 1.5
    assert len(rows(session, "top_customers")) == 10
    share = by_id(view, "top_share").output
    assert share is not None and share.text is not None
    assert share.text.startswith("The top ten customers made ")
    assert share.row_count == 10
    patterns = {str(r["pattern"]) for r in rows(session, "planted")}
    assert patterns == {"none", "burst", "round_amount", "shared_device", "rapid_in_out"}
    # The chart draws the monthly totals.
    chart = by_id(view, "monthly_chart")
    assert chart.state == "fresh"
    assert chart.output is not None and chart.output.row_count == 12


def test_editing_the_first_cell_reruns_only_the_cells_that_depend_on_it(
    session: NotebookSession,
) -> None:
    assert session.run(None, "all", mcp=False).done.wait(120)
    before = finished(session)
    first = by_id(session.view(), "card_payments")
    edited = first.source.replace(
        "where channel = 'card'", "where channel = 'card' and amount > 50"
    )
    assert edited != first.source
    session.edit(EditNotebookIn(ops=[SetSource(op="set_source", cell=first.key, source=edited)]))
    assert states(session.view()) == {
        "card_payments": "stale",
        "monthly_totals": "stale",
        "monthly_chart": "stale",
        "weekly_counts": "stale",
        "burst_week": "stale",
        "top_customers": "stale",
        "top_share": "stale",
        "planted": "fresh",
    }

    ticket = session.run("card_payments", "cell", mcp=False)
    assert ticket.done.wait(120)
    assert ticket.labels == [
        "card_payments",
        "monthly_totals",
        "weekly_counts",
        "burst_week",
        "top_customers",
    ]
    after = finished(session)
    for name in ticket.labels:
        assert after[name] != before[name]
    # `planted` reads the source itself, so it didn't run. The Python cell waits to be run.
    assert after["planted"] == before["planted"]
    view = session.view()
    assert by_id(view, "planted").state == "fresh"
    assert by_id(view, "top_share").state == "stale"
    assert by_id(view, "monthly_chart").state == "fresh"
