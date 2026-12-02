"""Profile sampling at 20 million rows. Marked `slow`: run it with `uv run pytest -m slow`.

Compares the kept method (a Bernoulli sample copied into a temporary table) with
the two it replaced or was measured against: a reservoir sample in a temporary
table, and `USING SAMPLE` in every profile query. The kept method has to be the
fastest and find the same things as profiling every row.
"""

import time
from collections.abc import Callable

import duckdb
import pytest
from fixtures import transactions

from stelle.data.files import first_row
from stelle.data.models import ColumnProfile
from stelle.data.profile import (
    SAMPLE_SEED,
    _profile_columns,  # pyright: ignore[reportPrivateUsage]
    profile_relation,
    sample_percent,
)

pytestmark = pytest.mark.slow

ROWS = 20_000_000
SAMPLE_ROWS = 1_000_000


@pytest.fixture(scope="module")
def con(tmp_path_factory: pytest.TempPathFactory) -> duckdb.DuckDBPyConnection:
    path = transactions.generate(tmp_path_factory.mktemp("sampling") / "tx.parquet", rows=ROWS)
    connection = duckdb.connect()
    connection.execute(f"CREATE VIEW transactions AS SELECT * FROM read_parquet('{path}')")
    return connection


def _noop() -> None:
    pass


def _timed(run: Callable[[], list[ColumnProfile]]) -> tuple[float, dict[str, ColumnProfile]]:
    started = time.perf_counter()
    columns = run()
    return time.perf_counter() - started, {c.name: c for c in columns}


def _kept(cur: duckdb.DuckDBPyConnection) -> list[ColumnProfile]:
    return profile_relation(
        cur, "transactions", ROWS, sample_above=1, sample_rows=SAMPLE_ROWS, check=_noop
    ).columns


def _temp_reservoir(cur: duckdb.DuckDBPyConnection) -> list[ColumnProfile]:
    cur.execute(
        "CREATE OR REPLACE TEMP TABLE reservoir_sample AS SELECT * FROM transactions "
        f"USING SAMPLE reservoir({SAMPLE_ROWS} ROWS) REPEATABLE ({SAMPLE_SEED})"
    )
    return _profile_columns(cur, "reservoir_sample", SAMPLE_ROWS, _noop)


def _per_query(cur: duckdb.DuckDBPyConnection) -> list[ColumnProfile]:
    source = (
        f"(SELECT * FROM transactions USING SAMPLE "
        f"{sample_percent(SAMPLE_ROWS, ROWS)!r}% (bernoulli, {SAMPLE_SEED})) AS s"
    )
    row = first_row(cur, f"SELECT count(*) FROM {source}")
    assert row is not None
    return _profile_columns(cur, source, int(row[0]), _noop)


def _full(cur: duckdb.DuckDBPyConnection) -> list[ColumnProfile]:
    return _profile_columns(cur, "transactions", ROWS, _noop)


def _busiest(column: ColumnProfile) -> int:
    bins = column.histogram or []
    counts = [b.count for b in bins]
    return counts.index(max(counts))


def test_kept_sampling_is_fastest_and_accurate(con: duckdb.DuckDBPyConnection) -> None:
    cur = con.cursor()
    kept_seconds, kept = _timed(lambda: _kept(cur))
    reservoir_seconds, _ = _timed(lambda: _temp_reservoir(cur))
    per_query_seconds, _ = _timed(lambda: _per_query(cur))
    _, full = _timed(lambda: _full(cur))
    print(
        f"\n20M rows: kept {kept_seconds:.1f} s, temp reservoir {reservoir_seconds:.1f} s, "
        f"per-query bernoulli {per_query_seconds:.1f} s"
    )
    assert kept_seconds <= reservoir_seconds
    assert kept_seconds <= per_query_seconds

    assert {v.value for v in kept["amount"].top_values[:3]} == {100, 500, 1000}
    assert _busiest(kept["ts"]) == _busiest(full["ts"])
    for name, column in full.items():
        assert abs(kept[name].null_rate - column.null_rate) < 0.005, name
    for field in ("mean",):
        got, want = getattr(kept["amount"], field), getattr(full["amount"], field)
        assert abs(got - want) / want < 0.02
    assert kept["amount"].quartiles is not None and full["amount"].quartiles is not None
    for got, want in zip(kept["amount"].quartiles, full["amount"].quartiles, strict=True):
        assert abs(got - want) / want < 0.02


def test_sample_is_the_same_every_time(con: duckdb.DuckDBPyConnection) -> None:
    sums: set[tuple[int, int]] = set()
    for threads in (1, 4, 4):
        cur = con.cursor()
        cur.execute(f"SET threads = {threads}")
        profiled = profile_relation(
            cur, "transactions", ROWS, sample_above=1, sample_rows=SAMPLE_ROWS, check=_noop
        )
        amount = next(c for c in profiled.columns if c.name == "amount")
        sums.add((profiled.profiled_rows, amount.top_values[0].count))
    assert len(sums) == 1
