"""Explain in child processes: the catalog survives the trip, a child that runs out of
time is ended, and a child that answers is reused."""

import pytest

from stelle.core.errors import StelleError
from stelle.data import explain_process
from stelle.data.catalog import Catalog, CatalogTable
from stelle.data.explain import ExplainLimits, explain_within_limits
from stelle.data.explain_process import catalog_from_json, catalog_to_json


def cte_chain(n: int) -> str:
    ctes = ", ".join(f"c{i} AS (SELECT * FROM {f'c{i - 1}' if i else 't'})" for i in range(n))
    return f"WITH {ctes} SELECT * FROM c{n - 1}"


def _children() -> list[explain_process._Child]:  # pyright: ignore[reportPrivateUsage]
    pool = explain_process._pool()  # pyright: ignore[reportPrivateUsage]
    return list(pool._idle)  # pyright: ignore[reportPrivateUsage]


def test_catalog_round_trip() -> None:
    catalog = Catalog(
        "ws",
        [
            CatalogTable("ws", "main", "t", columns=[("a", "INTEGER")], source="t"),
            CatalogTable("pg", "public", "u", columns=[("b", "VARCHAR")], attached=True),
        ],
    )
    assert catalog_from_json(catalog_to_json(catalog)) == catalog
    assert catalog_from_json(catalog_to_json(None)) is None


def test_catalog_reaches_the_child() -> None:
    catalog = Catalog("ws", [CatalogTable("ws", "main", "t", columns=[("amount", "DOUBLE")])])
    out = explain_within_limits("SELECT * FROM t", catalog, ExplainLimits())
    assert out.ok and out.statement and out.statement.query
    assert [o.name for o in out.statement.query.outputs] == ["amount"]


def test_a_child_that_answers_is_reused() -> None:
    explain_within_limits("SELECT 1", None, ExplainLimits())
    before = {c.process.pid for c in _children()}
    explain_within_limits("SELECT 2", None, ExplainLimits())
    assert {c.process.pid for c in _children()} & before


def test_a_child_that_runs_out_of_time_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[explain_process._Child] = []  # pyright: ignore[reportPrivateUsage]
    original = explain_process._Child.__init__  # pyright: ignore[reportPrivateUsage]

    def record(self: explain_process._Child) -> None:  # pyright: ignore[reportPrivateUsage]
        original(self)
        started.append(self)

    monkeypatch.setattr(explain_process._Child, "__init__", record)  # pyright: ignore[reportPrivateUsage]
    explain_process._pool().close()  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(StelleError) as info:
        explain_within_limits(cte_chain(1_000), None, ExplainLimits(timeout_seconds=0.3))
    assert info.value.code == "explain_too_complex"
    assert started
    assert started[0].process.poll() is not None
    assert started[0] not in _children()
