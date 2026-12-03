"""Explain's input limits and time limit: over either, `explain_too_complex`, never a hang."""

import time

import pytest

from stelle.core.errors import StelleError
from stelle.data.catalog import Catalog, CatalogTable
from stelle.data.explain import ExplainLimits, explain_sql, explain_within_limits

LIMITS = ExplainLimits()


def chained_ors(n: int) -> str:
    return "SELECT * FROM t WHERE " + " OR ".join(f"a = {i}" for i in range(n))


def wide_select(n: int) -> str:
    return "SELECT " + ", ".join(f"a{i} + b{i} AS c{i}" for i in range(n)) + " FROM t"


def cte_chain(n: int) -> str:
    ctes = ", ".join(f"c{i} AS (SELECT * FROM {f'c{i - 1}' if i else 't'})" for i in range(n))
    return f"WITH {ctes} SELECT * FROM c{n - 1}"


def too_complex(limits: ExplainLimits, sql: str) -> StelleError:
    with pytest.raises(StelleError) as info:
        explain_within_limits(sql, None, limits)
    assert info.value.code == "explain_too_complex"
    return info.value


def test_a_thousand_chained_ors_is_too_deep() -> None:
    started = time.monotonic()
    error = too_complex(LIMITS, chained_ors(1_000))
    assert time.monotonic() - started < 2
    assert "levels deep" in error.message
    assert "limit is 500" in error.message


def test_chained_ors_under_the_depth_limit_explain() -> None:
    out = explain_within_limits(chained_ors(400), None, LIMITS)
    assert out.ok


def test_three_hundred_output_columns_explain_quickly() -> None:
    started = time.monotonic()
    out = explain_within_limits(wide_select(300), None, LIMITS)
    assert out.ok and out.statement and out.statement.query
    assert len(out.statement.query.outputs) == 300
    assert out.statement.query.outputs[299].sources == ["t.a299", "t.b299"]
    assert time.monotonic() - started < 3


def test_wide_table_with_a_catalog_explains_quickly() -> None:
    columns = [(f"a{i}", "INTEGER") for i in range(300)] + [(f"b{i}", "INTEGER") for i in range(300)]
    catalog = Catalog("ws", [CatalogTable("ws", "main", "t", columns=columns)])
    started = time.monotonic()
    out = explain_within_limits(wide_select(300), catalog, LIMITS)
    assert out.ok and out.statement and out.statement.query
    assert out.statement.query.outputs[7].sources == ["t.a7", "t.b7"]
    assert time.monotonic() - started < 3


def test_statement_length_limit() -> None:
    sql = "SELECT 1 AS x" + " " * 2_000
    error = too_complex(ExplainLimits(max_chars=1_000), sql)
    assert "2,013 characters" in error.message


def test_item_limit() -> None:
    sql = "SELECT * FROM t WHERE a IN (" + ", ".join(str(i) for i in range(500)) + ")"
    error = too_complex(ExplainLimits(max_items=200), sql)
    assert "parts" in error.message
    assert explain_within_limits(sql, None, LIMITS).ok


def test_deep_brackets_are_too_complex_without_limits() -> None:
    sql = "SELECT " + "(" * 300 + "1" + ")" * 300
    with pytest.raises(StelleError) as info:
        explain_sql(sql)
    assert info.value.code == "explain_too_complex"
    assert "nested too deeply" in info.value.message


def test_time_limit() -> None:
    # About 8,000 nodes, under the item limit, and several seconds of work.
    limits = ExplainLimits(timeout_seconds=0.5)
    started = time.monotonic()
    error = too_complex(limits, cte_chain(1_000))
    assert time.monotonic() - started < 1.5
    assert "longer than 0.5 seconds" in error.message


def test_explain_stops_its_own_work_after_the_time_limit() -> None:
    limits = ExplainLimits(timeout_seconds=0.3)
    for _ in range(2):
        too_complex(limits, cte_chain(1_000))
    # Both workers were busy with the slow statements. A small one gets a worker
    # back soon, because the slow ones notice the deadline and stop.
    started = time.monotonic()
    out = explain_within_limits("SELECT 1", None, ExplainLimits(timeout_seconds=20))
    assert out.ok
    assert time.monotonic() - started < 5
