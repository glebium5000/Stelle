"""Profiles: what they find, the cache, sampling, jobs and the size cap."""

import json
import shutil
import time
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fixtures import transactions

import stelle.data.profile as profile_module
from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.jobs import JobStatus
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine
from stelle.data.models import MCP_MAX_CHARS, ColumnProfile, ImportFileOut, ProfileOut


def _profile(d: Dispatcher, table: str, actor: str = "ui", **args: Any) -> ProfileOut:
    result = d.call("data_profile_table", {"table": table, **args}, actor)
    assert isinstance(result, Completed)
    return ProfileOut.model_validate(result.output)


def _column(out: ProfileOut, name: str) -> ColumnProfile:
    assert out.profile is not None
    return next(c for c in out.profile.columns if c.name == name)


def _codes(column: ColumnProfile) -> set[str]:
    return {f.code for f in column.flags}


@pytest.fixture
def loaded(dispatcher: Dispatcher, engine: DataEngine, data_dir: Path) -> Dispatcher:
    """Transactions linked, with no background profile."""
    assert data_dir.is_dir()
    engine.profile_on_import = False
    result = dispatcher.call(
        "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
    )
    assert isinstance(result, Completed)
    return dispatcher


def test_transactions_profile_finds_the_planted_patterns(loaded: Dispatcher) -> None:
    started = time.monotonic()
    out = _profile(loaded, "transactions")
    assert time.monotonic() - started < 5
    assert out.status == "done" and not out.from_cache and out.profile is not None
    assert out.profile.row_count == out.profile.profiled_rows == 50_000
    assert not out.profile.sampled
    assert len(out.profile.columns) == 12

    # Round amounts are the most common amounts.
    amount = _column(out, "amount")
    assert amount.category == "number"
    assert {v.value for v in amount.top_values[:3]} == {100.0, 500.0, 1000.0}
    assert amount.min is not None and amount.max is not None and amount.mean is not None
    assert amount.quartiles is not None and len(amount.quartiles) == 3
    assert amount.outliers and "outliers" in _codes(amount)

    # The burst week is the busiest bin of the timestamp histogram.
    ts = _column(out, "ts")
    assert ts.category == "date" and ts.histogram is not None
    assert len(ts.histogram) == 20
    busiest = max(ts.histogram, key=lambda b: b.count)
    assert busiest.start <= "2026-03-02" and busiest.end >= "2026-03-09"
    others = sorted(b.count for b in ts.histogram if b is not busiest)
    assert busiest.count > 1.3 * others[len(others) // 2]
    assert sum(b.count for b in ts.histogram) == 50_000

    # Shared devices top the device ids, and the label column is mostly null.
    device = _column(out, "device_id")
    assert all(str(v.value).startswith("dev_shared_") for v in device.top_values[:5])
    planted = _column(out, "planted_pattern")
    assert planted.null_count == 47_250
    assert "mostly_null" in _codes(planted)
    assert planted.distinct_count == 4 and not planted.distinct_approximate

    txn = _column(out, "txn_id")
    assert txn.min == 1 and txn.max == 50_000 and txn.distinct_count == 50_000
    assert txn.histogram is not None and sum(b.count for b in txn.histogram) == 50_000


def test_second_profile_comes_from_the_cache(loaded: Dispatcher, workspace: Workspace) -> None:
    first = _profile(loaded, "transactions")
    second = _profile(loaded, "transactions")
    assert not first.from_cache and second.from_cache
    assert first.profile == second.profile
    assert list((workspace.cache_dir / "profiles").glob("*.json"))
    assert not _profile(loaded, "transactions", refresh=True).from_cache


def test_changing_a_linked_file_invalidates_the_cache(
    loaded: Dispatcher, workspace: Workspace
) -> None:
    assert _profile(loaded, "transactions").profile is not None
    target = workspace.root / "data" / "transactions.parquet"
    transactions.generate(target.with_suffix(".new"), rows=2_000, seed=7)
    shutil.move(target.with_suffix(".new"), target)
    again = _profile(loaded, "transactions")
    assert not again.from_cache
    assert again.profile is not None and again.profile.row_count == 2_000


def test_changing_a_table_invalidates_the_cache(dispatcher: Dispatcher) -> None:
    def create(sql: str) -> None:
        assert isinstance(
            dispatcher.call("data_create_table", {"name": "nums", "sql": sql}, "ui"), Completed
        )

    create("SELECT range AS n FROM range(100)")
    assert not _profile(dispatcher, "nums").from_cache
    assert _profile(dispatcher, "nums").from_cache
    dispatcher.call("data_remove_source", {"name": "nums"}, "ui")
    create("SELECT range AS n FROM range(150)")
    out = _profile(dispatcher, "nums")
    assert not out.from_cache
    assert out.profile is not None and out.profile.row_count == 150
    # Same rows, different schema.
    dispatcher.call("data_remove_source", {"name": "nums"}, "ui")
    create("SELECT range::VARCHAR AS n FROM range(150)")
    assert not _profile(dispatcher, "nums").from_cache


def test_removing_a_source_deletes_its_profile(loaded: Dispatcher, workspace: Workspace) -> None:
    _profile(loaded, "transactions")
    assert list((workspace.cache_dir / "profiles").glob("*.json"))
    loaded.call("data_remove_source", {"name": "transactions"}, "ui")
    assert not list((workspace.cache_dir / "profiles").glob("*.json"))


def test_big_tables_are_sampled(loaded: Dispatcher) -> None:
    out = _profile(loaded, "transactions", sample_above=10_000, sample_rows=20_000)
    assert out.profile is not None
    assert out.profile.sampled
    rows = out.profile.profiled_rows
    assert out.profile.row_count == 50_000 and 19_000 < rows < 21_000
    assert out.note is not None and f"random sample of {rows:,} of 50,000 rows" in out.note
    assert sum(v.count for v in _column(out, "channel").top_values) == rows
    # The planted patterns survive sampling.
    assert {v.value for v in _column(out, "amount").top_values[:3]} == {100, 500, 1000}
    ts = _column(out, "ts").histogram
    assert ts is not None
    busiest = max(ts, key=lambda b: b.count)
    assert busiest.start <= "2026-03-05" < busiest.end

    again = _profile(loaded, "transactions", sample_above=10_000, sample_rows=20_000, refresh=True)
    assert again.profile is not None and again.profile.profiled_rows == rows


def test_sampling_follows_the_settings(loaded: Dispatcher) -> None:
    loaded.settings.data.sample_above = 10_000
    loaded.settings.data.sample_rows = 5_000
    out = _profile(loaded, "transactions")
    assert out.profile is not None and out.profile.sampled
    assert 4_500 < out.profile.profiled_rows < 5_500

    # A value passed with the call wins over the setting.
    full = _profile(loaded, "transactions", sample_above=1_000_000)
    assert full.profile is not None and not full.profile.sampled
    assert full.profile.profiled_rows == 50_000


def test_distinct_counts_are_approximate_for_many_rows(
    loaded: Dispatcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profile_module, "EXACT_DISTINCT_UP_TO", 1_000)
    out = _profile(loaded, "transactions")
    txn = _column(out, "txn_id")
    assert txn.distinct_approximate
    assert txn.distinct_count is not None and 45_000 < txn.distinct_count < 55_000


FLAGS_SQL = """
SELECT
    range AS n,
    CASE WHEN (range) < 5 THEN range END AS mostly_null,
    'GBP' AS currency,
    (range * 3)::VARCHAR AS numeric_text,
    strftime(DATE '2026-01-01' + range::INTEGER, '%Y-%m-%d') AS date_text,
    'cust_' || lpad(range::VARCHAR, 6, '0') AS customer_ref,
    'item ' || (range % 7) AS label,
    CASE WHEN range = 99 THEN 1000000.0 ELSE range % 10 END AS spiky,
    DATE '2026-01-01' + range::INTEGER AS day,
    range % 2 = 0 AS even
FROM range(100)
"""


def test_flags_say_why(dispatcher: Dispatcher) -> None:
    assert isinstance(
        dispatcher.call("data_create_table", {"name": "flags", "sql": FLAGS_SQL}, "ui"), Completed
    )
    out = _profile(dispatcher, "flags")
    expected: dict[str, set[str]] = {
        "n": set(),
        "mostly_null": {"mostly_null"},
        "currency": {"single_value"},
        "numeric_text": {"numbers_as_text"},
        "date_text": {"dates_as_text", "looks_like_id"},
        "customer_ref": {"looks_like_id"},
        "label": set(),
        "spiky": {"outliers"},
        "day": set(),
        "even": set(),
    }
    for name, codes in expected.items():
        column = _column(out, name)
        assert _codes(column) == codes, (name, column.flags)
        for flag in column.flags:
            assert flag.reason.endswith(".") and "\n" not in flag.reason
    assert "95%" in _column(out, "mostly_null").flags[0].reason
    assert "'GBP'" in _column(out, "currency").flags[0].reason
    assert _column(out, "spiky").outliers == 1
    day = _column(out, "day")
    assert day.category == "date" and day.min == "2026-01-01" and day.histogram is not None
    assert day.histogram[0].start == "2026-01-01"
    assert _column(out, "even").category == "boolean"
    assert _column(out, "label").histogram is None


def test_columns_filter(loaded: Dispatcher) -> None:
    out = _profile(loaded, "transactions", columns=["amount", "TS", "nope"])
    assert out.profile is not None
    assert [c.name for c in out.profile.columns] == ["ts", "amount"]
    assert out.note is not None and "nope" in out.note


def test_unknown_table(loaded: Dispatcher) -> None:
    with pytest.raises(StelleError) as err:
        _profile(loaded, "ghosts")
    assert err.value.code == "source_not_found"


def test_mcp_profile_stays_under_the_cap(dispatcher: Dispatcher) -> None:
    columns = ", ".join(
        f"'value ' || ((range * {i}) % 997) || ' ' || repeat('x', 150) AS c{i}" for i in range(60)
    )
    sql = f"SELECT {columns} FROM range(500)"
    assert isinstance(
        dispatcher.call("data_create_table", {"name": "wide", "sql": sql}, "ui"), Completed
    )
    ui = _profile(dispatcher, "wide")
    assert ui.profile is not None and len(ui.profile.columns) == 60
    mcp = _profile(dispatcher, "wide", actor="mcp:test")
    assert mcp.profile is not None
    assert len(mcp.profile.model_dump_json()) <= MCP_MAX_CHARS
    assert 0 < len(mcp.profile.columns) < 60
    assert mcp.note is not None and "columns" in mcp.note


@pytest.mark.usefixtures("data_dir")
def test_import_starts_a_background_profile(dispatcher: Dispatcher, engine: DataEngine) -> None:
    result = dispatcher.call(
        "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
    )
    assert isinstance(result, Completed)
    job_id = ImportFileOut.model_validate(result.output).sources[0].profile_job_id
    assert job_id is not None
    job = engine.jobs.wait(job_id, 30)
    assert job.status == JobStatus.DONE
    assert _profile(dispatcher, "transactions").from_cache


@pytest.mark.usefixtures("data_dir")
def test_background_profile_uses_the_settings(dispatcher: Dispatcher, engine: DataEngine) -> None:
    dispatcher.settings.data.sample_above = 10_000
    dispatcher.settings.data.sample_rows = 5_000
    result = dispatcher.call(
        "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
    )
    assert isinstance(result, Completed)
    job_id = ImportFileOut.model_validate(result.output).sources[0].profile_job_id
    assert job_id is not None
    assert engine.jobs.wait(job_id, 30).status == JobStatus.DONE
    out = _profile(dispatcher, "transactions")
    assert out.from_cache and out.profile is not None and out.profile.sampled


@pytest.mark.usefixtures("data_dir")
def test_failed_background_profile_leaves_the_import(
    dispatcher: Dispatcher, engine: DataEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise duckdb.InvalidInputException("profiling broke")

    monkeypatch.setattr("stelle.data.engine.profile_relation", broken)
    result = dispatcher.call(
        "data_import_file", {"path": "data/transactions.parquet", "mode": "link"}, "ui"
    )
    assert isinstance(result, Completed)
    job_id = ImportFileOut.model_validate(result.output).sources[0].profile_job_id
    assert job_id is not None
    job = engine.jobs.wait(job_id, 30)
    assert job.status == JobStatus.FAILED
    assert job.error is not None and "profiling broke" in job.error.message
    listed = dispatcher.call("data_list_sources", {}, "ui")
    assert isinstance(listed, Completed)
    assert '"transactions"' in json.dumps(listed.output)


def test_profile_can_be_cancelled(engine: DataEngine) -> None:
    with engine.db.write() as con:
        con.execute(
            "CREATE VIEW slow AS SELECT a.range AS x FROM range(200000) a, range(200000) b "
            "WHERE (a.range * b.range) % 7 = 3"
        )
    job = engine.start_profile("slow", sample_above=10**9, sample_rows=1_000)
    deadline = time.monotonic() + 10
    while engine.jobs.get(job.id).status != JobStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.3)
    started = time.monotonic()
    engine.jobs.cancel(job.id)
    done = engine.jobs.wait(job.id, 5)
    assert done.status == JobStatus.CANCELLED
    assert time.monotonic() - started < 1


def test_running_profile_returns_its_job(engine: DataEngine, dispatcher: Dispatcher) -> None:
    with engine.db.write() as con:
        con.execute(
            "CREATE VIEW slow AS SELECT a.range AS x FROM range(200000) a, range(200000) b "
            "WHERE (a.range * b.range) % 7 = 3"
        )
    out = _profile(dispatcher, "slow", actor="mcp:test", wait_seconds=0.2)
    assert out.status == "running" and out.job_id is not None
    assert out.note is not None and out.job_id in out.note
    again = engine.start_profile("slow", sample_above=10**9, sample_rows=1_000)
    assert again.id == out.job_id
    cancelled = dispatcher.call("data_cancel_job", {"job_id": out.job_id}, "mcp:test")
    assert isinstance(cancelled, Completed) and cancelled.output["status"] == "cancelled"
    assert not isinstance(cancelled, Pending)
