"""Templates against real notebooks: ranking for a cell, applying, previewing, saving."""

import json
from pathlib import Path
from typing import Any

import pytest

from stelle.core.dispatcher import Dispatcher
from stelle.core.errors import StelleError
from stelle.core.workspace import Workspace
from stelle.data.charts import notebook as charts
from stelle.data.charts.models import (
    ApplyChartTemplateIn,
    ListChartTemplatesIn,
    PreviewIn,
    SaveChartTemplateIn,
    SlotPick,
)
from stelle.data.notebooks.document import Document
from stelle.data.notebooks.runtime import NotebookManager
from tests.data.charts.conftest import FIXTURES, OWN_MAPPING, TEMPLATES, MakeNotebook
from tests.data.notebooks.conftest import WriteNotebook, by_id, cell, ok

ALL = sorted(TEMPLATES)


def fields(value: object) -> set[str]:
    """Every field a spec reads from its data."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
            if key in ("field", "regression", "on") and isinstance(item, str):
                found.add(item)
            else:
                found |= fields(item)  # pyright: ignore[reportUnknownArgumentType]
    elif isinstance(value, list):
        for item in value:  # pyright: ignore[reportUnknownVariableType]
            found |= fields(item)  # pyright: ignore[reportUnknownArgumentType]
    return found


def made_by_transforms(spec: dict[str, Any]) -> set[str]:
    text = json.dumps(spec)
    return {"direction"} if '"as": "direction"' in text else set()


def run_all(dispatcher: Dispatcher, notebook: str) -> dict[str, Any]:
    out = ok(
        dispatcher.call("data_run_notebook_cell", {"notebook": notebook, "scope": "all"}, "ui")
    )
    assert out["status"] == "done", out
    return out


# Ranking


def test_templates_are_ranked_for_a_cell_and_the_rest_hidden(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("period_over_period")
    args = ListChartTemplatesIn(notebook=notebook, cell="period_over_period_rows")
    out = charts.list_templates(manager, args, mcp=False)
    assert [c.name for c in out.columns or []] == ["order_date", "revenue"]
    ids = [m.template.id for m in out.matches]
    assert ids[0] == "period_over_period"
    assert set(ids) == {
        "period_over_period",
        "anomaly_bands",
        "running_balance",
        "sources_sinks",
        "round_amounts",
    }
    assert all(m.fits and not m.missing for m in out.matches)
    assert [m.score for m in out.matches] == sorted((m.score for m in out.matches), reverse=True)
    assert out.templates == []

    everything = charts.list_templates(
        manager, args.model_copy(update={"show_all": True}), mcp=False
    )
    assert len(everything.matches) == 15
    assert [m.template.id for m in everything.matches][: len(ids)] == ids
    hidden = {m.template.id: m for m in everything.matches if not m.fits}
    assert len(hidden) == 10
    assert hidden["candlestick"].missing == ["high", "low", "close"]
    assert hidden["waterfall"].missing == ["label"]
    reason = next(g.reason for g in hidden["waterfall"].guesses if g.slot == "label")
    assert reason == "Label: needs a text or category column, and there isn't one free"


def test_listing_without_a_cell_gives_every_template(manager: NotebookManager) -> None:
    out = charts.list_templates(manager, ListChartTemplatesIn(), mcp=False)
    assert len(out.templates) == 15 and out.matches == [] and out.columns is None
    finance = charts.list_templates(manager, ListChartTemplatesIn(group="finance"), mcp=False)
    assert [t.id for t in finance.templates] == [
        "candlestick",
        "period_over_period",
        "running_balance",
        "waterfall",
    ]
    with pytest.raises(StelleError) as err:
        charts.list_templates(manager, ListChartTemplatesIn(notebook="charts"), mcp=False)
    assert err.value.code == "invalid_arguments"


def test_ranking_uses_distinct_counts_the_profiler_has_cached(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("account_velocity")
    cell_ = charts.charted_cell(manager, notebook, "account_velocity_rows")
    stats = charts.cached_stats(manager, cell_)
    assert stats["account_id"].distinct == 40
    out = charts.list_templates(
        manager, ListChartTemplatesIn(notebook=notebook, cell="account_velocity_rows"), mcp=False
    )
    top = out.matches[0]
    assert top.template.id == "account_velocity"
    assert top.guesses[0].reason == (
        "Account: `account_id`, text, looks like an account id, 40 distinct values"
    )


def test_a_cell_has_to_have_run_and_have_rows_to_chart(
    manager: NotebookManager, write_notebook: WriteNotebook
) -> None:
    write_notebook(
        "plain",
        "Some words.\n\n"
        + cell("sql", "select 1 as n", "numbers")
        + cell("vega-lite", '{"mark": "bar"}', "chart", data="numbers"),
    )
    for name, code, says in [
        ("numbers", "cell_not_runnable", "Run it, then pick a chart"),
        ("chart", "invalid_cell", "is a chart, so it has no rows to chart"),
        ("nope", "cell_not_found", "nope"),
    ]:
        with pytest.raises(StelleError) as err:
            charts.list_templates(
                manager, ListChartTemplatesIn(notebook="plain", cell=name), mcp=False
            )
        assert err.value.code == code
        assert says in err.value.message


# Applying


def test_every_template_applies_to_its_fixture_and_the_cells_run(
    dispatcher: Dispatcher,
    manager: NotebookManager,
    workspace: Workspace,
    charts_notebook: MakeNotebook,
) -> None:
    notebook = charts_notebook(*ALL)
    path = workspace.notebooks / f"{notebook}.md"
    for template_id in ALL:
        before = path.read_bytes()
        out = charts.apply(
            manager,
            ApplyChartTemplateIn(
                notebook=notebook, cell=f"{template_id}_rows", template=template_id
            ),
        )
        after = path.read_bytes()
        assert {k: v for k, v in out.mapping.items() if v} == OWN_MAPPING[template_id]
        has_prep = TEMPLATES[template_id].prep is not None
        assert [c.language for c in out.cells] == (["sql"] if has_prep else []) + ["vega-lite"]
        chart = out.cells[-1]
        assert chart.id == template_id
        assert chart.data == (f"{template_id}_data" if has_prep else f"{template_id}_rows")
        # Only lines are added, right after the charted cell, and the file still round-trips.
        changes = [
            line
            for line in out.diff.splitlines()
            if line[:1] in "+-" and not line.startswith(("+++", "---"))
        ]
        assert changes and all(line.startswith("+") for line in changes)
        assert Document.from_bytes(after).to_bytes() == after
        assert len(after) > len(before)
        doc = Document.from_bytes(after)
        ids = [c.id for c in doc.cells]
        at = ids.index(f"{template_id}_rows")
        assert ids[at + 1 : at + 1 + len(out.cells)] == [c.id for c in out.cells]

    run_all(dispatcher, notebook)
    view = manager.session(notebook).view()
    assert len([c for c in view.cells if c.kind == "vega-lite"]) == 15
    for template_id in ALL:
        chart = by_id(view, template_id)
        assert chart.kind == "vega-lite" and chart.data is not None
        spec = json.loads(chart.source)
        data = by_id(view, chart.data)
        assert data.state == "fresh", (template_id, data.output)
        assert data.output is not None and data.output.columns is not None
        assert (data.output.row_count or 0) > 0
        columns = {c.name for c in data.output.columns}
        # The chart only reads columns its data cell has.
        assert fields(spec) - made_by_transforms(spec) <= columns, template_id
    # Opening the file again changes nothing in it.
    final = path.read_bytes()
    assert Document.from_bytes(final).to_bytes() == final


def test_applied_cells_are_ordinary_cells_in_the_file(
    manager: NotebookManager, workspace: Workspace, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("running_balance")
    charts.apply(
        manager,
        ApplyChartTemplateIn(
            notebook=notebook,
            cell="running_balance_rows",
            template="running_balance",
            options={"grain": "week", "opening": 250.5},
            chart="balance",
        ),
    )
    text = (workspace.notebooks / f"{notebook}.md").read_text(encoding="utf-8")
    assert "```sql {#balance_data}\nwith changes as (" in text
    assert "date_trunc('week', \"booked_at\")::timestamp as period" in text
    assert "250.5 + sum(change) over (order by period) as balance\nfrom changes" in text
    assert "```vega-lite {#balance data=balance_data}\n{\n" in text
    assert "{{" not in text


def test_ids_stay_free_when_a_template_is_applied_twice(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("waterfall")
    args = ApplyChartTemplateIn(notebook=notebook, cell="waterfall_rows", template="waterfall")
    first = charts.apply(manager, args)
    second = charts.apply(manager, args.model_copy(update={"mapping": {"order": None}}))
    assert [c.id for c in first.cells] == ["waterfall_data", "waterfall"]
    assert [c.id for c in second.cells] == ["waterfall_2_data", "waterfall_2"]
    assert second.mapping["order"] is None
    assert "NULL as position" in second.cells[0].source
    for chart, says in [("waterfall", "already has a cell called waterfall"), ("1st", "usable")]:
        with pytest.raises(StelleError) as err:
            charts.apply(manager, args.model_copy(update={"chart": chart}))
        assert err.value.code == "invalid_cell"
        assert says in err.value.message


def test_a_new_cell_never_takes_the_place_of_a_table_a_cell_reads(
    dispatcher: Dispatcher,
    manager: NotebookManager,
    workspace: Workspace,
    write_notebook: WriteNotebook,
) -> None:
    """A table called `waterfall`, read by a cell: a chart cell of that id would shadow it."""
    data = workspace.root / "data"
    data.mkdir(exist_ok=True)
    (data / "waterfall.csv").write_bytes((FIXTURES / "waterfall.csv").read_bytes())
    ok(dispatcher.call("data_import_file", {"path": "data/waterfall.csv", "mode": "link"}, "ui"))
    write_notebook("books", cell("sql", "select * from waterfall", "lines"))
    run_all(dispatcher, "books")
    args = ApplyChartTemplateIn(notebook="books", cell="lines", template="waterfall")
    with pytest.raises(StelleError) as err:
        charts.apply(manager, args.model_copy(update={"chart": "waterfall"}))
    assert "reads a table called waterfall" in err.value.message
    out = charts.apply(manager, args)
    assert [c.id for c in out.cells] == ["waterfall_2_data", "waterfall_2"]
    run_all(dispatcher, "books")
    view = manager.session("books").view()
    assert by_id(view, "lines").state == "fresh"
    assert by_id(view, "waterfall_2_data").state == "fresh"


def test_applying_checks_the_template_the_columns_and_the_options(
    manager: NotebookManager, workspace: Workspace, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("waterfall")
    path = workspace.notebooks / f"{notebook}.md"
    before = path.read_bytes()
    base = {"notebook": notebook, "cell": "waterfall_rows", "template": "waterfall"}
    for changes, code, says in [
        ({"template": "nope"}, "chart_template_not_found", "no chart template called 'nope'"),
        ({"template": "candlestick"}, "chart_template_mismatch", "doesn't fit this cell"),
        ({"mapping": {"amount": "half"}}, "chart_template_mismatch", "half is varchar"),
        ({"options": {"bins": 3}}, "chart_template_mismatch", "has no option called bins"),
        ({"cell": "missing"}, "cell_not_found", "missing"),
    ]:
        with pytest.raises(StelleError) as err:
            charts.apply(manager, ApplyChartTemplateIn.model_validate({**base, **changes}))
        assert err.value.code == code
        assert says in err.value.message
    assert path.read_bytes() == before


def test_a_template_with_a_prep_step_cannot_chart_a_python_cell(
    dispatcher: Dispatcher, manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    python = cell("python", 'stelle.cell("candlestick_rows")', "frame")
    notebook = charts_notebook("candlestick", extra=python)
    session = manager.session(notebook)
    ticket = session.run("frame", "cell", mcp=False)
    assert ticket.done.wait(60)
    out = charts.list_templates(
        manager, ListChartTemplatesIn(notebook=notebook, cell="frame", show_all=True), mcp=False
    )
    by_template = {m.template.id: m for m in out.matches}
    # Candlestick draws the rows as they are, so it's the one that can go on a Python cell.
    assert by_template["candlestick"].fits
    blocked = by_template["period_over_period"]
    assert not blocked.fits and blocked.missing == []
    assert blocked.blocked is not None and "SQL cells can't read Python cells" in blocked.blocked
    with pytest.raises(StelleError) as err:
        charts.apply(
            manager,
            ApplyChartTemplateIn(notebook=notebook, cell="frame", template="period_over_period"),
        )
    assert err.value.code == "chart_template_mismatch"
    applied = charts.apply(
        manager, ApplyChartTemplateIn(notebook=notebook, cell="frame", template="candlestick")
    )
    assert [(c.language, c.data) for c in applied.cells] == [("vega-lite", "frame")]


def test_applying_while_the_open_copy_has_unsaved_edits_says_so(
    dispatcher: Dispatcher, manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    from stelle.data.notebooks.models import EditNotebookIn, InsertCell

    notebook = charts_notebook("waterfall")
    session = manager.session(notebook)
    session.edit(
        EditNotebookIn(ops=[InsertCell(op="insert", kind="sql", source="select 1", id="draft")])
    )
    args = ApplyChartTemplateIn(notebook=notebook, cell="waterfall_rows", template="waterfall")
    out = charts.apply(manager, args)
    assert out.note is not None and "unsaved" in out.note
    diff = charts.apply_diff(manager, args)
    assert diff.error is None and [c.id for c in diff.cells] == ["waterfall_2_data", "waterfall_2"]
    assert diff.diff.count("\n+```") == 4


# Previews


@pytest.mark.parametrize("template_id", ["anomaly_bands", "candlestick", "small_multiples"])
def test_a_preview_draws_the_cells_first_rows(
    manager: NotebookManager, charts_notebook: MakeNotebook, template_id: str
) -> None:
    notebook = charts_notebook(template_id)
    out = charts.preview(
        manager, PreviewIn(notebook=notebook, cell=f"{template_id}_rows", template=template_id)
    )
    assert out.error is None
    assert out.rows and out.sampled_rows == out.total_rows
    assert out.spec == json.loads(out.rendered.cells[-1].source)
    assert fields(out.spec) - made_by_transforms(out.spec) <= set(out.rows[0])
    # Times reach the chart as ISO text the browser reads as local time.
    first = out.rows[0]
    stamp = first.get("period") or first.get("trade_date")
    assert isinstance(stamp, str) and stamp.endswith("T00:00:00")
    # A preview adds nothing to the notebook.
    assert template_id not in [c.id for c in manager.session(notebook).view().cells]


def test_a_preview_is_capped_and_follows_the_mapping_and_options(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    notebook = charts_notebook("scatter_trend")
    out = charts.preview(
        manager,
        PreviewIn(
            notebook=notebook,
            cell="scatter_trend_rows",
            template="scatter_trend",
            mapping={"x": "signups", "y": "ad_spend", "series": None},
            options={"points": 100},
            max_rows=50,
        ),
    )
    assert out.rendered.mapping == {"x": "signups", "y": "ad_spend", "series": None}
    assert len(out.rows) == 50
    assert out.spec["layer"][0]["encoding"]["x"]["title"] == "signups"
    assert "color" not in out.spec["layer"][0]["encoding"]
    assert "limit 100" in out.rendered.cells[0].source


def test_a_prep_step_runs_where_it_can_reach_nothing_else(
    manager: NotebookManager, charts_notebook: MakeNotebook, workspace: Workspace
) -> None:
    import pyarrow as pa

    rows = pa.table({"n": [1, 2, 3]})
    assert charts.run_prep('select sum(n) as total from "rows"', "rows", rows).to_pylist() == [
        {"total": 6}
    ]
    secret = workspace.root / "secret.csv"
    secret.write_text("a\n1\n", encoding="utf-8")
    for sql in (
        f"select * from read_csv('{secret.as_posix()}')",
        "select * from waterfall",
    ):
        with pytest.raises(Exception, match=r"(?i)disabled|not allowed|does not exist|read"):
            charts.run_prep(sql, "rows", rows)
    with pytest.raises(StelleError):
        charts.run_prep('create table t as select * from "rows"', "rows", rows)


def test_chart_values_are_what_the_browser_gets() -> None:
    import datetime as dt
    import decimal

    import pyarrow as pa

    table = pa.table(
        {
            "d": [dt.date(2026, 3, 1), None],
            "t": [dt.datetime(2026, 3, 1, 9, 30, 15, 250000), dt.datetime(2026, 3, 1)],
            "z": pa.array(
                [dt.datetime(2026, 3, 1, 12, tzinfo=dt.UTC)] * 2, type=pa.timestamp("us", tz="UTC")
            ),
            "m": [decimal.Decimal("12.50"), decimal.Decimal("0")],
            "f": [float("nan"), 1.5],
            "b": [True, False],
            "s": ["a", None],
        }
    )
    assert charts.chart_rows(table, 5) == [
        {
            "d": "2026-03-01T00:00:00",
            "t": "2026-03-01T09:30:15.25",
            "z": "2026-03-01T12:00:00",
            "m": 12.5,
            "f": None,
            "b": True,
            "s": "a",
        },
        {
            "d": None,
            "t": "2026-03-01T00:00:00",
            "z": "2026-03-01T12:00:00",
            "m": 0.0,
            "f": 1.5,
            "b": False,
            "s": None,
        },
    ]
    assert len(charts.chart_rows(table, 1)) == 1


# Saving a chart as a template

LINE = json.dumps(
    {
        "title": "Revenue by day",
        "mark": "line",
        "transform": [{"filter": "datum.revenue > 0 && datum['order_date'] != null"}],
        "encoding": {
            "x": {"field": "order_date", "type": "temporal", "title": "order_date"},
            "y": {"field": "revenue", "type": "quantitative"},
            "tooltip": [{"field": "revenue"}],
        },
    },
    indent=2,
)


def with_chart(charts_notebook: MakeNotebook, *more: str) -> str:
    chart = cell("vega-lite", LINE, "by_day", data="period_over_period_rows")
    return charts_notebook("period_over_period", *more, extra=chart)


def test_a_saved_chart_applies_to_another_table_of_the_same_shape(
    dispatcher: Dispatcher,
    manager: NotebookManager,
    workspace: Workspace,
    charts_notebook: MakeNotebook,
) -> None:
    notebook = with_chart(charts_notebook, "anomaly_bands")
    saved = charts.save(
        manager,
        SaveChartTemplateIn(
            notebook=notebook,
            cell="by_day",
            name="Daily line",
            group="finance",
            question="How much each day?",
        ),
        "workspace",
    )
    assert (saved.id, saved.origin, saved.path) == (
        "daily_line",
        "workspace",
        "charts/templates/daily_line.yaml",
    )
    assert [(s.name, s.kind) for s in saved.template.slots] == [
        ("order_date", "temporal"),
        ("revenue", "quantitative"),
    ]
    assert (workspace.root / saved.path).read_text(encoding="utf-8") == saved.yaml
    assert "{{order_date|field}}" in saved.yaml and "{{revenue|datum}} > 0" in saved.yaml
    assert "{{order_date|datum}} != null" in saved.yaml
    assert "title: '{{order_date}}'" in saved.yaml

    # It shows beside the built-in ones, marked as the workspace's.
    listed = charts.list_templates(
        manager, ListChartTemplatesIn(notebook=notebook, cell="anomaly_bands_rows"), mcp=False
    )
    mine = next(m for m in listed.matches if m.template.id == "daily_line")
    assert mine.template.origin == "workspace" and mine.fits
    assert {g.slot: g.column for g in mine.guesses} == {
        "order_date": "txn_date",
        "revenue": "txn_amount",
    }

    # A different table with a date and a number: the columns have other names.
    applied = charts.apply(
        manager,
        ApplyChartTemplateIn(notebook=notebook, cell="anomaly_bands_rows", template="daily_line"),
    )
    assert applied.mapping == {"order_date": "txn_date", "revenue": "txn_amount"}
    [chart] = applied.cells
    spec = json.loads(chart.source)
    assert chart.data == "anomaly_bands_rows"
    assert spec["encoding"]["x"] == {"field": "txn_date", "type": "temporal", "title": "txn_date"}
    assert spec["encoding"]["y"]["field"] == "txn_amount"
    assert spec["transform"] == [{"filter": 'datum["txn_amount"] > 0 && datum["txn_date"] != null'}]
    assert spec["title"] == "Revenue by day"
    run_all(dispatcher, notebook)


def test_saving_to_the_user_folder_shows_in_every_workspace(
    manager: NotebookManager, config_dir: Path, charts_notebook: MakeNotebook
) -> None:
    notebook = with_chart(charts_notebook)
    args = SaveChartTemplateIn(notebook=notebook, cell="by_day", name="Daily line")
    saved = charts.save(manager, args, "user")
    path = config_dir / "charts" / "templates" / "daily_line.yaml"
    assert saved.origin == "user" and saved.path == str(path)
    assert path.read_text(encoding="utf-8") == saved.yaml
    assert not (manager.engine.workspace.root / "charts").exists()
    listed = charts.list_templates(manager, ListChartTemplatesIn(group="general"), mcp=False)
    assert [(t.id, t.origin) for t in listed.templates][-1] == ("daily_line", "user")
    # The same name in the workspace would be skipped on load, so each place is checked alone.
    draft = charts.save_draft(manager, args, "user")
    assert draft.error is not None and draft.error.code == "chart_template_exists"
    again = charts.save_draft(manager, args.model_copy(update={"replace": True}), "user")
    assert again.error is None and again.replaces and again.yaml == saved.yaml


def test_picked_slots_set_names_kinds_and_which_columns_count(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    notebook = with_chart(charts_notebook)
    draft = charts.draft_template(
        manager,
        SaveChartTemplateIn(
            notebook=notebook,
            cell="by_day",
            name="Revenue by Day!",
            slots=[
                SlotPick(column="order_date", slot="when", hint="the booking date"),
                SlotPick(column="revenue", slot="money"),
            ],
        ),
    )
    assert draft.id == "revenue_by_day"
    assert [(s.name, s.kind, s.hint, s.names) for s in draft.slots] == [
        ("when", "temporal", "the booking date", ["order_date"]),
        ("money", "quantitative", None, ["revenue"]),
    ]
    assert draft.spec["encoding"]["x"]["field"] == "{{when|field}}"
    assert draft.question == "Revenue by Day!"

    def refused(**changes: Any) -> StelleError:
        base = {"notebook": notebook, "cell": "by_day", "name": "Daily line"}
        with pytest.raises(StelleError) as err:
            charts.draft_template(manager, SaveChartTemplateIn.model_validate({**base, **changes}))
        return err.value

    assert "no column called price" in refused(slots=[{"column": "price"}]).message
    assert (
        "is picked twice" in refused(slots=[{"column": "revenue"}, {"column": "revenue"}]).message
    )
    assert (
        "which a temporal slot doesn't take"
        in refused(slots=[{"column": "revenue", "kind": "temporal"}]).message
    )
    assert (
        "can't be a slot name" in refused(slots=[{"column": "revenue", "slot": "source"}]).message
    )
    assert refused(name="!!!").code == "invalid_chart_template"
    assert "isn't a chart" in refused(cell="period_over_period_rows").message
    # A name that is already one of Stelle's own templates drafts fine and is refused on save.
    with pytest.raises(StelleError) as err:
        charts.save(
            manager,
            SaveChartTemplateIn(notebook=notebook, cell="by_day", name="Waterfall"),
            "workspace",
        )
    assert err.value.code == "chart_template_exists"
    # A column left out of the slots stays in the spec as it is.
    only = charts.draft_template(
        manager,
        SaveChartTemplateIn(
            notebook=notebook, cell="by_day", name="One slot", slots=[SlotPick(column="revenue")]
        ),
    )
    assert only.spec["encoding"]["x"]["field"] == "order_date"


def test_a_chart_that_uses_no_column_cannot_be_a_template(
    manager: NotebookManager, charts_notebook: MakeNotebook
) -> None:
    extra = cell("vega-lite", '{"mark": "bar"}', "empty", data="waterfall_rows") + cell(
        "vega-lite", "", "blank", data="waterfall_rows"
    )
    notebook = charts_notebook("waterfall", extra=extra)
    for name, code, says in [
        ("empty", "invalid_chart_template", "doesn't use any column"),
        ("blank", "invalid_cell", "has no spec to save yet"),
    ]:
        with pytest.raises(StelleError) as err:
            charts.draft_template(
                manager, SaveChartTemplateIn(notebook=notebook, cell=name, name="Nothing")
            )
        assert err.value.code == code
        assert says in err.value.message
    with pytest.raises(StelleError) as err:
        charts.save(
            manager,
            SaveChartTemplateIn(notebook=notebook, cell="empty", name="Waterfall"),
            "workspace",
        )
    assert err.value.code == "invalid_chart_template"
