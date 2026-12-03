"""data_explain_sql, data_format_sql and data_schema through the dispatcher."""

import json
from pathlib import Path

import pytest

from stelle.core.audit import AuditFilter
from stelle.core.dispatcher import Completed, Dispatcher
from stelle.data.engine import DataEngine
from stelle.data.formatting import format_sql
from stelle.data.models import MCP_MAX_CHARS, ExplainOut, FormatSqlOut, SchemaOut


@pytest.fixture
def loaded(dispatcher: Dispatcher, engine: DataEngine, data_dir: Path) -> Dispatcher:
    """Transactions and game events linked, with no background profiles."""
    assert data_dir.is_dir()
    engine.profile_on_import = False
    for path in ("data/transactions.parquet", "data/game_events.parquet"):
        assert isinstance(
            dispatcher.call("data_import_file", {"path": path, "mode": "link"}, "ui"), Completed
        )
    return dispatcher


def _explain(d: Dispatcher, sql: str, actor: str = "mcp:test") -> ExplainOut:
    result = d.call("data_explain_sql", {"sql": sql}, actor)
    assert isinstance(result, Completed)
    return ExplainOut.model_validate(result.output)


def test_explain_drop_runs_nothing(loaded: Dispatcher) -> None:
    out = _explain(loaded, "DROP TABLE transactions")
    assert out.ok and out.statement is not None
    assert out.statement.type == "drop"
    assert out.statement.target == "transactions"
    count = loaded.call("data_query", {"sql": "SELECT count(*) AS n FROM transactions"}, "ui")
    assert isinstance(count, Completed)
    assert count.output["total_rows"] == 1
    listed = loaded.call("data_list_sources", {}, "ui")
    assert isinstance(listed, Completed)
    assert "transactions" in json.dumps(listed.output)


def test_explain_uses_the_workspace_catalog(loaded: Dispatcher) -> None:
    out = _explain(
        loaded,
        "SELECT t.*, g.event_type FROM transactions t JOIN game_events g "
        "ON g.player_id = t.customer_id WHERE t.amount > 1000 AND t.nope = 1",
    )
    assert out.ok and out.statement is not None and out.statement.query is not None
    query = out.statement.query
    tables = {t.name: t for t in query.tables}
    assert tables["transactions"].source == "transactions"
    assert tables["transactions"].source_kind == "parquet"
    assert "linked to the Parquet file data/transactions.parquet" in tables["transactions"].sentence
    assert "amount" in tables["transactions"].columns
    # t.* expands to the twelve transaction columns, plus event_type.
    assert len(query.outputs) == 13
    assert query.outputs[0].sources == ["transactions.txn_id"]
    assert [w.message for w in out.warnings] == ["`transactions` has no column `nope`."]


def test_explain_parse_error(loaded: Dispatcher) -> None:
    out = _explain(loaded, "SELECT FROM WHERE")
    assert not out.ok and out.error is not None and out.statement is None


def test_explain_is_audited_for_mcp(loaded: Dispatcher) -> None:
    _explain(loaded, "SELECT 1")
    entries = loaded.audit.read(AuditFilter(tool="data_explain_sql"))
    assert entries and entries[-1].result["ok"] is True
    assert entries[-1].action_class == "read"


@pytest.mark.parametrize(
    ("sql", "formatted"),
    [
        ("select a,b from t where x=1", "SELECT\n  a,\n  b\nFROM t\nWHERE\n  x = 1"),
        ("select a from t where b is not null", "SELECT\n  a\nFROM t\nWHERE\n  b IS NOT NULL"),
        ("select a from t where b not in (1,2)", "SELECT\n  a\nFROM t\nWHERE\n  b NOT IN (1, 2)"),
        (
            "select a from t where b not between 1 and 2",
            "SELECT\n  a\nFROM t\nWHERE\n  b NOT BETWEEN 1 AND 2",
        ),
        ("select 1;", "SELECT\n  1;"),
        ("select 1; select 2", "SELECT\n  1;\n\nSELECT\n  2"),
        ("select a -- the a\nfrom t", "SELECT\n  a /* the a */\nFROM t"),
    ],
)
def test_format(sql: str, formatted: str) -> None:
    out = format_sql(sql)
    assert out.note is None
    assert out.sql == formatted
    assert out.changed


def test_format_leaves_unparseable_sql_alone() -> None:
    out = format_sql("select from where (")
    assert out.sql == "select from where (" and not out.changed
    assert out.note is not None and "parse" in out.note


def test_format_keeps_comments_or_leaves_sql_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    import stelle.data.formatting as formatting

    def drop_comments(self: formatting._Generator, expression: object) -> str:  # pyright: ignore[reportPrivateUsage]
        return "SELECT 1"

    monkeypatch.setattr(formatting._Generator, "generate", drop_comments)  # pyright: ignore[reportPrivateUsage]
    sql = "select 1 -- keep me"
    out = format_sql(sql)
    assert out.sql == sql and not out.changed
    assert out.note == "Formatting would drop a comment, so the SQL is unchanged."


def test_format_through_the_dispatcher(dispatcher: Dispatcher) -> None:
    result = dispatcher.call("data_format_sql", {"sql": "select 1"}, "mcp:test")
    assert isinstance(result, Completed)
    out = FormatSqlOut.model_validate(result.output)
    assert out.sql == "SELECT\n  1"


def test_schema(loaded: Dispatcher) -> None:
    result = loaded.call(
        "data_create_table", {"name": "big_spenders", "sql": "SELECT 1 AS x"}, "ui"
    )
    assert isinstance(result, Completed)
    result = loaded.call("data_schema", {}, "mcp:test")
    assert isinstance(result, Completed)
    out = SchemaOut.model_validate(result.output)
    assert not out.truncated
    by_name = {s.name: s for s in out.sources}
    assert set(by_name) == {"transactions", "game_events", "big_spenders"}
    assert by_name["transactions"].mode == "link"
    assert by_name["big_spenders"].mode is None
    [table] = by_name["transactions"].tables
    assert table.row_count == 50_000 and table.type == "view"
    assert table.columns is not None
    assert [c.name for c in table.columns][:3] == ["txn_id", "ts", "customer_id"]
    assert {c.name: c.type for c in table.columns}["amount"] == "DECIMAL(12,2)"
    [spenders] = by_name["big_spenders"].tables
    assert spenders.columns is not None and spenders.columns[0].name == "x"


def test_schema_is_capped_for_mcp(dispatcher: Dispatcher) -> None:
    columns = ", ".join(f"1 AS a_rather_long_column_name_{i}" for i in range(120))
    for i in range(8):
        result = dispatcher.call(
            "data_create_table", {"name": f"wide_{i}", "sql": f"SELECT {columns}"}, "ui"
        )
        assert isinstance(result, Completed)
    ui = dispatcher.call("data_schema", {}, "ui")
    assert isinstance(ui, Completed)
    assert not SchemaOut.model_validate(ui.output).truncated
    mcp = dispatcher.call("data_schema", {}, "mcp:test")
    assert isinstance(mcp, Completed)
    out = SchemaOut.model_validate(mcp.output)
    assert out.truncated and out.note is not None and "data_describe_table" in out.note
    assert len(out.model_dump_json()) <= MCP_MAX_CHARS
    tables = [t for s in out.sources for t in s.tables]
    assert len(tables) == 8
    assert tables[0].columns is not None and tables[-1].columns is None


def _outputs_sql(n: int) -> str:
    return "SELECT " + ", ".join(f"amount * {i} AS a{i}" for i in range(n)) + " FROM transactions"


def test_explain_for_mcp_drops_positions_over_the_cap(loaded: Dispatcher) -> None:
    sql = _outputs_sql(100)
    ui = _explain(loaded, sql, actor="ui")
    assert len(ui.model_dump_json()) > MCP_MAX_CHARS
    assert ui.note is None and ui.statement is not None and ui.statement.query is not None
    assert all(o.start is not None for o in ui.statement.query.outputs)

    out = _explain(loaded, sql)
    assert len(out.model_dump_json()) <= MCP_MAX_CHARS
    assert out.note is not None and "Positions" in out.note and "left out from" not in out.note
    assert out.statement is not None and out.statement.query is not None
    query = out.statement.query
    assert out.statement.start is None and query.start is None
    assert len(query.outputs) == 100
    assert all(o.start is None and o.end is None and o.text for o in query.outputs)
    assert all(c.references == [] for c in query.columns)


def test_explain_for_mcp_trims_items_when_positions_arent_enough(loaded: Dispatcher) -> None:
    out = _explain(loaded, _outputs_sql(150))
    assert len(out.model_dump_json()) <= MCP_MAX_CHARS
    assert out.note is not None
    assert "output columns" in out.note and "of 150 output columns" in out.note
    assert out.statement is not None and out.statement.query is not None
    query = out.statement.query
    assert query.columns == []
    assert 50 < len(query.outputs) < 150
    # Items are cut from the end, so the first outputs stay.
    assert [o.name for o in query.outputs[:3]] == ["a0", "a1", "a2"]
