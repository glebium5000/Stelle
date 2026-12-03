import shutil
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest
from fixtures import charts as chart_fixtures

from stelle.core.dispatcher import Dispatcher
from stelle.core.workspace import Workspace
from stelle.data.charts.models import ChartTemplate
from stelle.data.charts.store import builtin_templates
from stelle.data.models import Column
from stelle.data.notebooks.runtime import NotebookManager, manager_for
from tests.data.conftest import UI
from tests.data.notebooks.conftest import WriteNotebook, cell, ok

FIXTURES = Path(__file__).parent / "fixtures"
TEMPLATES: dict[str, ChartTemplate] = {t.template.id: t.template for t in builtin_templates()}

OWN_MAPPING: dict[str, dict[str, str]] = {
    "ab_test": {"variant": "variant", "outcome": "converted"},
    "account_velocity": {"account": "account_id", "time": "txn_ts"},
    "activity_heatmap": {"time": "login_at"},
    "anomaly_bands": {"time": "txn_date", "value": "txn_amount"},
    "candlestick": {
        "time": "trade_date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
    },
    "conversion_funnel": {"step": "step", "user": "user_id", "order": "step_order"},
    "dau_mau": {"time": "event_date", "user": "player_id"},
    "period_over_period": {"time": "order_date", "value": "revenue"},
    "round_amounts": {"amount": "amount"},
    "running_balance": {"time": "booked_at", "amount": "amount"},
    "scatter_trend": {"x": "ad_spend", "y": "signups", "series": "channel"},
    "small_multiples": {"time": "order_date", "value": "sales", "category": "region"},
    "sources_sinks": {"time": "event_time", "amount": "coins_delta"},
    "stacked_area": {"time": "day", "value": "revenue", "category": "product"},
    "waterfall": {"label": "line_item", "amount": "amount", "order": "line_no"},
}
"""The column every slot should get when a template meets its own fixture."""

MakeNotebook = Callable[..., str]


@cache
def _fixture_columns(name: str) -> tuple[tuple[str, str], ...]:
    return tuple(chart_fixtures.columns(FIXTURES / f"{name}.csv"))


def fixture_columns(name: str) -> list[Column]:
    """A fixture's columns with the types DuckDB reads from the CSV. Each file is read once."""
    return [Column(name=n, type=t) for n, t in _fixture_columns(name)]


@pytest.fixture
def manager(dispatcher: Dispatcher) -> NotebookManager:
    return manager_for(dispatcher._context(UI))  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def write_notebook(workspace: Workspace) -> WriteNotebook:
    def write(name: str, text: str) -> Path:
        path = workspace.notebooks / f"{name}.md"
        path.write_bytes(text.encode("utf-8"))
        return path

    return write


@pytest.fixture
def charts_notebook(
    dispatcher: Dispatcher, workspace: Workspace, write_notebook: WriteNotebook
) -> MakeNotebook:
    """Link fixtures as tables, `<name>_sample`, and write a notebook with a run cell for each,
    `<name>_rows`."""

    def make(*names: str, notebook: str = "charts", extra: str = "") -> str:
        data = workspace.root / "data"
        data.mkdir(exist_ok=True)
        for name in names:
            shutil.copy(FIXTURES / f"{name}.csv", data / f"{name}_sample.csv")
            ok(
                dispatcher.call(
                    "data_import_file", {"path": f"data/{name}_sample.csv", "mode": "link"}, "ui"
                )
            )
        text = "# Charts\n\n" + "".join(
            cell("sql", f"select * from {name}_sample", f"{name}_rows") for name in names
        )
        write_notebook(notebook, text + extra)
        out = ok(
            dispatcher.call("data_run_notebook_cell", {"notebook": notebook, "scope": "all"}, "ui")
        )
        assert out["status"] == "done", out
        return notebook

    return make
