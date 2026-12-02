"""Explain: the corpus snapshots, spans, and the parts that don't need a workspace.

Each `explain_corpus/NN_name.sql` has a reviewed `NN_name.json` beside it, the
`ExplainOut` for that SQL against `CATALOG`. After a deliberate change, rewrite
the snapshots with `STELLE_UPDATE_SNAPSHOTS=1 uv run pytest tests/data/test_explain.py`
and review the diff.
"""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import sqlglot
from sqlglot.errors import ParseError

from stelle.data.catalog import Catalog, CatalogTable
from stelle.data.explain import explain_sql
from stelle.data.models import ExplainOut

CORPUS = Path(__file__).parent / "explain_corpus"
UPDATE = os.environ.get("STELLE_UPDATE_SNAPSHOTS") == "1"


def _table(name: str, columns: str, **extra: Any) -> CatalogTable:
    pairs = [c.split(":") for c in columns.split()]
    return CatalogTable(
        database=extra.pop("database", "workspace"),
        schema=extra.pop("schema", "main"),
        name=name,
        columns=[(n, t) for n, t in pairs],
        **extra,
    )


CATALOG = Catalog(
    default_database="workspace",
    tables=[
        _table(
            "transactions",
            "txn_id:BIGINT ts:TIMESTAMP customer_id:INTEGER merchant_id:INTEGER "
            "counterparty_id:INTEGER channel:VARCHAR direction:VARCHAR amount:DECIMAL(12,2) "
            "currency:VARCHAR country:VARCHAR device_id:VARCHAR planted_pattern:VARCHAR",
            type="view",
            source="transactions",
            source_kind="parquet",
            description="the linked Parquet file data/transactions.parquet",
        ),
        _table(
            "customers",
            "customer_id:INTEGER name:VARCHAR country:VARCHAR",
            source="customers",
            source_kind="csv",
            description="imported from the CSV file data/customers.csv",
        ),
        _table(
            "merchants",
            "merchant_id:INTEGER name:VARCHAR country:VARCHAR",
            source="merchants",
            source_kind="excel",
            description="imported from the Excel file data/merchants.xlsx",
        ),
        _table(
            "fx_rates",
            "currency:VARCHAR valid_from:TIMESTAMP rate:DOUBLE",
            source="fx_rates",
            source_kind="table",
            description="a table made from a query",
        ),
        _table(
            "game_events",
            "player_id:INTEGER ts:TIMESTAMP event_type:VARCHAR level:INTEGER",
            source="game_events",
            source_kind="parquet",
            description="the linked Parquet file data/game_events.parquet",
        ),
        _table(
            "users",
            "id:INTEGER email:VARCHAR",
            database="crm",
            schema="public",
            attached=True,
            source="crm",
            source_kind="postgres",
            description="in the attached Postgres database crm",
        ),
    ],
)

CASES = sorted(p.stem for p in CORPUS.glob("*.sql"))


def test_corpus_is_big_enough() -> None:
    assert len(CASES) >= 25


def _explain(case: str) -> tuple[str, ExplainOut]:
    sql = (CORPUS / f"{case}.sql").read_text(encoding="utf-8")
    return sql, explain_sql(sql, CATALOG)


@pytest.mark.parametrize("case", CASES)
def test_matches_snapshot(case: str) -> None:
    _, out = _explain(case)
    got = out.model_dump(mode="json")
    snapshot = CORPUS / f"{case}.json"
    if UPDATE:
        snapshot.write_text(json.dumps(got, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert snapshot.exists(), f"no snapshot for {case}; run with STELLE_UPDATE_SNAPSHOTS=1"
    assert got == json.loads(snapshot.read_text(encoding="utf-8"))


def _items(value: Any, path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(value, dict):
        mapping = cast(dict[str, Any], value)
        if {"start", "end", "text", "sentence"} <= mapping.keys():
            yield path, mapping
        for key, item in mapping.items():
            yield from _items(item, f"{path}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(cast(list[Any], value)):
            yield from _items(item, f"{path}[{i}]")


@pytest.mark.parametrize("case", CASES)
def test_spans_highlight_the_right_text(case: str) -> None:
    sql, out = _explain(case)
    dumped = out.model_dump(mode="json")
    tables = {item["text"] for path, item in _items(dumped) if ".tables[" in path}
    for path, item in _items(dumped):
        start, end, text = item["start"], item["end"], item["text"]
        assert 0 <= start < end <= len(sql), path
        assert sql[start:end] == text, path
        assert text == text.strip(), path
        assert text.count("(") == text.count(")"), (path, text)
        assert text.count("'") % 2 == 0, (path, text)
        assert item["sentence"].endswith("."), path
        _check_kind(path, item, text, tables)
    for problem in out.warnings:
        if problem.start is not None and problem.end is not None:
            assert 0 <= problem.start < problem.end <= len(sql)


def _check_kind(path: str, item: dict[str, Any], text: str, tables: set[str]) -> None:
    """Each kind of item covers the part of the SQL it describes.

    Columns that come from `*` point at the star, and columns sqlglot adds for a
    NATURAL join point at the table.
    """
    lowered = text.lower()
    field = path.rsplit(".", 1)[-1].split("[")[0]
    if field == "tables":
        last = item["name"].split(".")[-1].lower()
        assert last.strip("'\"") in lowered or "(" in item["name"], (path, text)
    elif field == "columns" and "*" not in text and text not in tables:
        assert item["column"].lower() in lowered, (path, text)
    elif field == "joins":
        assert "join" in lowered or text.startswith(","), (path, text)
        assert item["right"].lower() in lowered, (path, text)
    elif field == "filters":
        sqlglot.parse_one(text, read="duckdb")
    elif field == "order_by":
        assert item["expression"].lower() in lowered, (path, text)
    elif field in ("limit", "offset"):
        assert lowered.startswith(field) and item["value"].rstrip("%") in text, (path, text)
    elif field == "ctes":
        assert lowered.startswith(item["name"].lower()), (path, text)
    elif field == "set_operations":
        assert item["operator"].split()[0] in lowered, (path, text)
    elif field == "outputs" and text != "*" and not text.endswith(".*"):
        sqlglot.parse_one(f"SELECT {text}", read="duckdb")
    elif field == "subqueries":
        assert "select" in lowered, (path, text)
    elif field in ("aggregates", "windows"):
        assert item["function"].split("_")[0] in lowered or "(" in text, (path, text)


def test_drop_explains_without_a_catalog() -> None:
    out = explain_sql("DROP TABLE x")
    assert out.ok and out.statement is not None
    assert out.statement.type == "drop"
    assert out.statement.target == "x"
    assert "Drops the table `x`" in out.statement.sentence


def test_parse_error_has_message_and_position() -> None:
    sql = "SELECT amount FROM transactions WHERE amount >"
    out = explain_sql(sql, CATALOG)
    assert not out.ok and out.statement is None and out.error is not None
    assert out.error.message.startswith("The SQL doesn't parse")
    assert out.error.line == 1
    assert out.error.start is not None and out.error.end is not None
    assert 0 <= out.error.start <= out.error.end <= len(sql)
    with pytest.raises(ParseError):
        sqlglot.parse_one(sql, read="duckdb")


def test_unterminated_string_is_an_error() -> None:
    out = explain_sql("SELECT 'abc FROM t", CATALOG)
    assert not out.ok and out.error is not None


def test_unknown_names_are_warnings() -> None:
    out = explain_sql("SELECT nope FROM transactions JOIN ghosts g ON g.id = 1", CATALOG)
    assert out.ok
    messages = " ".join(w.message for w in out.warnings)
    assert "`ghosts`" in messages


def test_without_catalog_no_warnings() -> None:
    out = explain_sql("SELECT a, b FROM anything WHERE c > 1")
    assert out.ok and out.warnings == []
    assert out.statement is not None and out.statement.query is not None
    assert [f.sentence for f in out.statement.query.filters] == ["Keeps rows where `c` is over 1."]


@pytest.mark.parametrize(
    ("condition", "sentence"),
    [
        ("amount > 1000", "Keeps rows where `amount` is over 1000."),
        ("amount >= 1000", "Keeps rows where `amount` is at least 1000."),
        ("amount < 5", "Keeps rows where `amount` is under 5."),
        ("amount <= 5", "Keeps rows where `amount` is at most 5."),
        ("country = 'GB'", "Keeps rows where `country` is 'GB'."),
        ("country != 'GB'", "Keeps rows where `country` isn't 'GB'."),
        ("country IS NULL", "Keeps rows where `country` is null."),
        ("country IS NOT NULL", "Keeps rows where `country` isn't null."),
        ("amount BETWEEN 1 AND 5", "Keeps rows where `amount` is between 1 and 5."),
        ("amount NOT BETWEEN 1 AND 5", "Keeps rows where `amount` isn't between 1 and 5."),
        ("country IN ('GB', 'DE')", "Keeps rows where `country` is one of 'GB', 'DE'."),
        ("country NOT IN ('GB')", "Keeps rows where `country` isn't one of 'GB'."),
        ("country LIKE 'G%'", "Keeps rows where `country` matches the pattern 'G%'."),
        ("country NOT LIKE 'G%'", "Keeps rows where `country` doesn't match the pattern 'G%'."),
        ("is_flagged", "Keeps rows where `is_flagged` is true."),
        ("a = 1 OR b = 2", "Keeps rows where `a` is 1 or `b` is 2."),
    ],
)
def test_filter_sentences(condition: str, sentence: str) -> None:
    out = explain_sql(f"SELECT * FROM t WHERE {condition}")
    assert out.statement is not None and out.statement.query is not None
    assert [f.sentence for f in out.statement.query.filters] == [sentence]


def test_explain_runs_nothing_for_every_statement_kind() -> None:
    for sql in [
        "INSERT INTO t VALUES (1), (2)",
        "UPDATE t SET a = 1 WHERE b > 2",
        "CREATE VIEW v AS SELECT 1",
        "COPY t TO 'out.csv'",
        "ATTACH 'x.db' AS x",
        "SET threads = 1",
        "SUMMARIZE t",
        "PIVOT t ON k USING sum(v)",
    ]:
        out = explain_sql(sql)
        assert out.ok, sql
        assert out.statement is not None and out.statement.sentence.endswith("."), sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT amount * 2 AS double_amount FROM transactions ORDER BY double_amount",
        "SELECT amount AS a FROM transactions WHERE a > 1 GROUP BY a",
        "SELECT * FROM transactions t, LATERAL (SELECT t.amount * 2 AS d) l",
        "SELECT list_transform([1, 2], x -> x + 1) AS l FROM transactions",
        "SELECT current_date, now(), t.ts FROM transactions t",
        "SELECT x FROM unnest([1, 2, 3]) AS t(x)",
        "SELECT * FROM transactions WHERE customer_id IN "
        "(SELECT customer_id FROM customers WHERE customers.country = transactions.country)",
        "SELECT * EXCLUDE (amount) FROM transactions",
        "SELECT * FROM 'data/*.parquet'",
    ],
)
def test_valid_sql_has_no_warnings(sql: str) -> None:
    out = explain_sql(sql, CATALOG)
    assert out.ok
    assert out.warnings == []
