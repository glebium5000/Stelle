"""SQL cells: views per notebook, reruns of dependants, states and the output cache."""

import threading
import time
from pathlib import Path

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.data.notebooks.models import EditNotebookIn, NotebookView, SetSource
from stelle.data.notebooks.runtime import NotebookManager
from stelle.data.notebooks.sql import schema_for
from tests.data.notebooks.conftest import WriteNotebook, by_id, cell, ok, states

CHAIN = (
    "# Chain\n\n"
    + cell("sql", "select 1 as n union all select 2", "base")
    + cell("sql", "select sum(n) as total from base", "total")
    + cell("sql", "select total * 2 as doubled from total", "doubled")
    + cell("sql", "select 42 as answer", "unrelated")
)


def run(manager: NotebookManager, name: str, cell_id: str | None, scope: str = "cell") -> list[str]:
    session = manager.session(name)
    ticket = session.run(cell_id, scope, mcp=False)  # type: ignore[arg-type]
    assert ticket.done.wait(30)
    return ticket.labels


def rows(manager: NotebookManager, name: str, cell_id: str) -> list[dict[str, object]]:
    session = manager.session(name)
    output = by_id(session.view(), cell_id).output
    assert output is not None
    page = session.cache.page(output.key, 0, 100)
    assert page is not None
    return page.to_pylist()


def test_schema_names() -> None:
    assert schema_for("demo") == "nb_demo"
    assert schema_for("q3_report") == "nb_q3_report"
    spaced, cased = schema_for("Q3 report"), schema_for("Demo")
    assert spaced.startswith("nb_q3_report_") and spaced != "nb_q3_report"
    assert cased.startswith("nb_demo_") and cased != schema_for("demo")
    assert schema_for("Q3 report") == spaced


def test_run_all_runs_cells_in_order_and_caches_them(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    before = manager.session("chain").view()
    assert set(states(before).values()) == {"stale"}

    assert run(manager, "chain", None, "all") == ["base", "total", "doubled", "unrelated"]
    view = manager.session("chain").view()
    assert set(states(view).values()) == {"fresh"}
    assert rows(manager, "chain", "doubled") == [{"doubled": 6}]
    total = by_id(view, "total")
    assert [r.label for r in total.reads] == ["base"]
    assert [r.label for r in total.read_by] == ["doubled"]
    assert total.output is not None
    assert total.output.row_count == 1
    assert total.output.columns is not None
    assert [c.name for c in total.output.columns] == ["total"]


def test_cells_are_views_in_the_notebooks_schema(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    run(manager, "chain", None, "all")
    sql = "select doubled::int from nb_chain.doubled"
    out = ok(dispatcher.call("data_query", {"sql": sql}, "mcp:test"))
    assert out["page"]["rows"] == [[6]]
    assert set(manager.sql.views("nb_chain")) == {"base", "total", "doubled", "unrelated"}


def test_rerunning_a_cell_reruns_only_the_cells_that_read_it(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    run(manager, "chain", None, "all")
    session = manager.session("chain")
    first = {c.id: c.output.finished_at for c in session.view().cells if c.output}

    assert run(manager, "chain", "base") == ["base", "total", "doubled"]
    second = {c.id: c.output.finished_at for c in session.view().cells if c.output}
    assert second["unrelated"] == first["unrelated"]
    for name in ("base", "total", "doubled"):
        assert second[name] > first[name]
    assert set(states(session.view()).values()) == {"fresh"}


def test_editing_a_cell_makes_it_and_its_readers_stale_until_it_runs(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    run(manager, "chain", None, "all")
    session = manager.session("chain")
    base = by_id(session.view(), "base")
    session.edit(
        EditNotebookIn(ops=[SetSource(op="set_source", cell=base.key, source="select 10 as n")])
    )
    assert states(session.view()) == {
        "base": "stale",
        "total": "stale",
        "doubled": "stale",
        "unrelated": "fresh",
    }
    # Until they run again, the stale cells keep showing what they last produced.
    stale = by_id(session.view(), "doubled").output
    assert stale is not None and stale.stale
    assert rows(manager, "chain", "doubled") == [{"doubled": 6}]
    assert run(manager, "chain", "base") == ["base", "total", "doubled"]
    assert set(states(session.view()).values()) == {"fresh"}
    assert rows(manager, "chain", "doubled") == [{"doubled": 20}]

    # Putting the old source back finds the old outputs again without running anything.
    session.edit(
        EditNotebookIn(
            ops=[
                SetSource(op="set_source", cell=base.key, source="select 1 as n union all select 2")
            ]
        )
    )
    assert set(states(session.view()).values()) == {"fresh"}
    assert rows(manager, "chain", "doubled") == [{"doubled": 6}]


def test_running_a_middle_cell_leaves_what_it_reads_alone(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    assert run(manager, "chain", "total") == ["total", "doubled"]
    view = manager.session("chain").view()
    assert states(view) == {
        "base": "stale",
        "total": "fresh",
        "doubled": "fresh",
        "unrelated": "stale",
    }
    # Running what it reads afterwards makes it stale, and it runs again with it.
    assert run(manager, "chain", "base") == ["base", "total", "doubled"]


def test_run_from_here(manager: NotebookManager, write_notebook: WriteNotebook) -> None:
    write_notebook("chain", CHAIN)
    assert run(manager, "chain", "doubled", "below") == ["doubled", "unrelated"]


def test_two_notebooks_with_the_same_cell_id_do_not_collide(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    for name, value in (("first", 1), ("second", 2)):
        write_notebook(
            name,
            cell("sql", f"select {value} as revenue", "monthly_revenue")
            + cell("sql", "select revenue * 10 as scaled from monthly_revenue", "scaled"),
        )
    run(manager, "first", None, "all")
    run(manager, "second", None, "all")
    assert rows(manager, "first", "scaled") == [{"scaled": 10}]
    assert rows(manager, "second", "scaled") == [{"scaled": 20}]
    out = ok(
        dispatcher.call(
            "data_query",
            {
                "sql": "select a.revenue, b.revenue from nb_first.monthly_revenue a, "
                "nb_second.monthly_revenue b"
            },
            "ui",
        )
    )
    assert out["page"]["rows"] == [[1, 2]]
    # Each still reruns on its own.
    run(manager, "first", "monthly_revenue")
    assert rows(manager, "second", "scaled") == [{"scaled": 20}]


def test_a_cell_can_shadow_a_table_and_still_reach_it(
    loaded: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "shadow",
        cell("sql", "select * from main.transactions limit 3", "transactions")
        + cell("sql", "select count(*) as n from transactions", "counted"),
    )
    run(manager, "shadow", None, "all")
    assert rows(manager, "shadow", "counted") == [{"n": 3}]


def test_cycle_is_reported_on_both_cells_and_runs_nothing(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "loop",
        cell("sql", "select * from b", "a")
        + cell("sql", "select * from a", "b")
        + cell("sql", "select * from a", "reader"),
    )
    session = manager.session("loop")
    view = session.view()
    for name in ("a", "b"):
        found = by_id(view, name)
        assert found.state == "error"
        assert found.error is not None
        assert found.error.code == "cell_cycle"
        assert "`a` and `b` read from each other" in found.error.message
    assert by_id(view, "reader").state == "error"

    assert run(manager, "loop", None, "all") == []
    with pytest.raises(StelleError) as err:
        session.run("a", "cell", mcp=False)
    assert err.value.code == "cell_not_runnable"
    assert manager.sql.views("nb_loop") == {}
    assert session.cache.keys() == []


def test_unknown_table_is_an_error_on_the_cell(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("typo", cell("sql", "select * from nowhere", "bad"))
    found = by_id(manager.session("typo").view(), "bad")
    assert found.state == "error"
    assert found.error is not None
    assert found.error.code == "unknown_cell"
    assert "nowhere" in found.error.message


def test_a_failing_cell_shows_its_error_and_its_readers_stay_stale(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "broken",
        cell("sql", "select 1 as n", "base")
        + cell("sql", "select missing_column from base", "bad")
        + cell("sql", "select * from bad", "reader"),
    )
    run(manager, "broken", None, "all")
    view = manager.session("broken").view()
    assert states(view) == {"base": "fresh", "bad": "error", "reader": "stale"}
    bad = by_id(view, "bad")
    assert bad.error is not None
    assert bad.error.code == "query_failed"
    assert "missing_column" in bad.error.message
    assert by_id(view, "reader").output is None

    # Run on its own, the reader says what's in its way.
    run(manager, "broken", "reader")
    reader = by_id(manager.session("broken").view(), "reader")
    assert reader.state == "error"
    assert reader.error is not None
    assert "`bad`, which failed" in reader.error.message


def test_cells_only_run_read_only_statements(
    loaded: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "writes",
        cell("sql", "create table sneaky as select 1", "make")
        + cell("sql", "select 1; drop table transactions", "two")
        + cell("sql", "copy (select 1) to 'out.csv'"),
    )
    run(manager, "writes", None, "all")
    view = manager.session("writes").view()
    codes = [c.error.code if c.error else None for c in view.cells if c.kind == "sql"]
    assert codes == ["query_not_read_only"] * 3
    make = by_id(view, "make")
    assert make.error is not None
    assert make.error.message.startswith("SQL cells only run statements that read data")
    assert manager.sql.views("nb_writes") == {}
    tables = ok(loaded.call("data_list_sources", {}, "ui"))
    assert [s["name"] for s in tables["sources"]] == ["transactions"]
    assert tables["other_tables"] == []


def test_describe_and_explain_run_but_only_queries_become_views(
    loaded: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "kinds",
        cell("sql", "explain select 1", "plan")
        + cell("sql", "describe transactions", "described")
        + cell("sql", "select 1 as x"),
    )
    run(manager, "kinds", None, "all")
    view = manager.session("kinds").view()
    assert [c.state for c in view.cells] == ["fresh", "fresh", "fresh"]
    assert set(manager.sql.views("nb_kinds")) == {"described"}


def test_removing_a_cell_drops_its_view(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    path = write_notebook("chain", CHAIN)
    run(manager, "chain", None, "all")
    path.write_text(cell("sql", "select 1 as n", "base"), encoding="utf-8")
    run(manager, "chain", "base")
    assert set(manager.sql.views("nb_chain")) == {"base"}


def test_outputs_survive_a_restart(
    dispatcher: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    from stelle.data.engine import close_all
    from stelle.data.notebooks.runtime import manager_for
    from tests.data.conftest import UI

    write_notebook("chain", CHAIN)
    run(manager, "chain", None, "all")
    close_all()
    again = manager_for(dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]
    assert again is not manager
    assert set(states(again.session("chain").view()).values()) == {"fresh"}
    assert rows(again, "chain", "doubled") == [{"doubled": 6}]


def test_cancel_stops_a_long_cell_and_what_is_queued(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    slow = "select count(*) from range(200000) a, range(200000) b where (a.range * b.range) % 7 = 3"
    write_notebook("slow", cell("sql", slow, "slow") + cell("sql", "select * from slow", "after"))
    session = manager.session("slow")
    ticket = session.run(None, "all", mcp=False)
    deadline = time.monotonic() + 10
    while by_id(session.view(), "slow").queued and time.monotonic() < deadline:
        time.sleep(0.02)
    view = session.view()
    assert by_id(view, "slow").state == "running"
    assert by_id(view, "after").queued
    time.sleep(0.2)
    started = time.monotonic()
    session.cancel()
    assert ticket.done.wait(5)
    assert time.monotonic() - started < 1
    view = session.view()
    assert states(view) == {"slow": "stale", "after": "stale"}
    assert by_id(view, "slow").note == "Cancelled."
    assert not view.running


def test_edits_while_a_run_is_going_do_not_mix_up_outputs(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("race", cell("sql", "select 1 as n", "base"))
    session = manager.session("race")
    gate = threading.Event()
    original = session._run_sql  # pyright: ignore[reportPrivateUsage]

    def held(*args: object) -> bool:
        gate.wait(5)
        return original(*args)  # type: ignore[arg-type]

    session._run_sql = held  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage]
    ticket = session.run("base", "cell", mcp=False)
    key = by_id(session.view(), "base").key
    session.edit(EditNotebookIn(ops=[SetSource(op="set_source", cell=key, source="select 2 as n")]))
    gate.set()
    assert ticket.done.wait(10)
    # The run was of the old source, so the edited cell is still waiting to run.
    assert by_id(session.view(), "base").state == "stale"


def test_showing_a_notebook_does_not_wait_behind_a_write(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook("chain", CHAIN)
    session = manager.session("chain")
    session.view()
    with manager.engine.db.write():
        assert manager.engine.db.write_pending
        # The table names are a few seconds old by now, and still good enough to show cells.
        manager.sql._known_at = 0.0  # pyright: ignore[reportPrivateUsage]
        started = time.monotonic()
        view = session.view()
        assert time.monotonic() - started < 1
    assert set(states(view).values()) == {"stale"}
    assert not manager.engine.db.write_pending


def test_view_for_mcp_has_previews_and_stays_under_the_cap(
    loaded: Dispatcher, manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    wide = ", ".join(f"repeat('x', 300) as c{i}" for i in range(40))
    text = cell("sql", "select txn_id, amount from transactions order by 1 limit 50", "small")
    text += "".join(cell("sql", f"select {wide}", f"wide_{i}") for i in range(6))
    write_notebook("big", text)
    run(manager, "big", None, "all")
    view: NotebookView = manager.session("big").view(mcp=True)
    assert len(view.model_dump_json()) <= 20_000
    small = by_id(view, "small").output
    assert small is not None
    assert small.row_count == 50
    assert small.preview is not None and len(small.preview) == 5
    assert small.preview[0][0] == 1
    assert view.note is not None and "cut" in view.note


def test_output_files_live_under_the_cache_folder(
    manager: NotebookManager, write_notebook: WriteNotebook, tmp_path: Path
) -> None:
    path = write_notebook("chain", CHAIN)
    before = path.read_bytes()
    run(manager, "chain", None, "all")
    assert path.read_bytes() == before
    folder = manager.cache_root / "nb_chain"
    assert len(list(folder.glob("*.arrow"))) == 4
    assert len(list(folder.glob("*.json"))) == 4
