import time
from pathlib import Path

import pytest
from fixtures import messy

from stelle.core.errors import StelleError
from stelle.core.jobs import JobStatus
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine
from stelle.data.models import ExportResultIn, ImportFileIn
from stelle.data.results import ResultInfo
from stelle.data.sources import Mode, load_sources
from tests.data.conftest import UI

LONG_QUERY = (
    "SELECT count(*) FROM range(200000) a, range(200000) b WHERE (a.range * b.range) % 7 = 3"
)


def _query(engine: DataEngine, sql: str) -> ResultInfo:
    job = engine.jobs.wait(engine.start_query(sql, UI).id, 60)
    assert job.status == JobStatus.DONE, job.error
    assert isinstance(job.result, ResultInfo)
    return job.result


def _rows(engine: DataEngine, sql: str) -> list[list[object]]:
    info = _query(engine, sql)
    _, rows = engine.page(info.id, 0, 10_000, mcp=False)
    return rows.rows


def _json_files(data: Path) -> None:
    (data / "people.json").write_text(
        '[{"id": 1, "name": "Ann", "tags": ["a"]}, {"id": 2, "name": "Bob", "tags": []}]',
        encoding="utf-8",
    )
    (data / "events.ndjson").write_text(
        '{"id": 1, "kind": "open"}\n{"id": 2, "kind": "close"}\n{"id": 3, "kind": "open"}\n',
        encoding="utf-8",
    )


FILES = [
    ("transactions.parquet", "transactions", 50_000),
    ("game_events.parquet", "game_events", None),
    ("messy/quoted_newlines.csv", "quoted_newlines", 20),
    ("messy/utf16_tab.tsv", "utf16_tab", 30),
    ("messy/cp1252_semicolon.csv", "cp1252_semicolon", 40),
    ("people.json", "people", 2),
    ("events.ndjson", "events", 3),
]


@pytest.mark.parametrize("mode", ["link", "import"])
def test_every_file_type_links_and_imports(
    engine: DataEngine, data_dir: Path, workspace: Workspace, secrets: Secrets, mode: Mode
) -> None:
    _json_files(data_dir)
    for path, name, expected in FILES:
        out = engine.import_file(ImportFileIn(path=f"data/{path}", mode=mode), UI)
        [source] = out.sources
        assert source.name == name
        assert source.mode == mode
        if expected is not None:
            assert source.row_count == expected
        assert _rows(engine, f"SELECT count(*) FROM {name}")[0][0] == source.row_count
    excel = engine.import_file(
        ImportFileIn(
            path="data/messy/multi_sheet.xlsx", mode=mode, sheet="Sales 2026", header_rows=2
        ),
        UI,
    )
    assert excel.sources[0].row_count == 5
    assert _rows(engine, 'SELECT "Q1 Revenue" FROM multi_sheet ORDER BY 1 LIMIT 1')

    expected_kind = "view" if mode == "link" else "table"
    listed = {s.name: s for s in engine.list_sources().sources}
    assert all(s.tables[0].type == expected_kind for s in listed.values())

    # Reopen the workspace from scratch, as on another machine: the database is gone.
    engine.close()
    workspace.database.unlink()
    for extra in workspace.database.parent.glob("workspace.duckdb.wal"):
        extra.unlink()
    reopened = DataEngine(workspace, workspace.load_settings(), secrets)
    try:
        again = {s.name: s for s in reopened.list_sources().sources}
        assert set(again) == set(listed)
        for name, info in again.items():
            assert info.status == "ok", (name, info.error)
            count = _rows(reopened, f'SELECT count(*) FROM "{name}"')[0][0]
            assert count == listed[name].tables[0].row_count
    finally:
        reopened.close()


def test_linked_file_changes_show_up(engine: DataEngine, workspace: Workspace) -> None:
    data = workspace.root / "data"
    data.mkdir()
    (data / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    engine.import_file(ImportFileIn(path="data/a.csv", mode="link"), UI)
    (data / "a.csv").write_text("x,y\n1,2\n3,4\n", encoding="utf-8")
    assert _rows(engine, "SELECT count(*) FROM a")[0][0] == 2


def test_excel_without_sheet_makes_one_source_per_sheet(engine: DataEngine, data_dir: Path) -> None:
    out = engine.import_file(ImportFileIn(path="data/messy/multi_sheet.xlsx"), UI)
    assert [s.name for s in out.sources] == [
        "multi_sheet_sales_2026",
        "multi_sheet_staff",
        "multi_sheet_notes",
    ]
    assert [s.sheet for s in out.sources] == ["Sales 2026", "Staff", "Notes"]


@pytest.mark.parametrize("name", sorted(messy.EXPECTED))
def test_messy_files_load_or_name_the_line(engine: DataEngine, data_dir: Path, name: str) -> None:
    args = ImportFileIn(path=f"data/messy/{name}")
    if messy.EXPECTED[name] == "loads":
        out = engine.import_file(args, UI)
        assert all(s.row_count > 0 for s in out.sources)
        return
    with pytest.raises(StelleError) as err:
        engine.import_file(args, UI)
    assert err.value.code == "file_has_bad_rows"
    for line in messy.RAGGED_BAD_LINES:
        assert f"line {line}" in err.value.message
    assert "too many columns" in err.value.message
    # Nothing half-made is left behind.
    assert engine.list_sources().sources == []
    assert load_sources(engine.workspace).sources == []


def test_skip_bad_rows_reports_them(engine: DataEngine, data_dir: Path) -> None:
    out = engine.import_file(ImportFileIn(path="data/messy/ragged.csv", skip_bad_rows=True), UI)
    [source] = out.sources
    assert source.row_count == 28
    assert source.skipped_rows == 2
    assert [b.line for b in source.bad_rows] == list(messy.RAGGED_BAD_LINES)
    [listed] = engine.list_sources().sources
    assert listed.skipped_rows == 2


def test_mixed_types_load_as_text(engine: DataEngine, data_dir: Path) -> None:
    out = engine.import_file(ImportFileIn(path="data/messy/mixed_types.csv"), UI)
    types = {c.name: c.type for c in out.sources[0].columns}
    assert types["amount"] == "VARCHAR"
    assert types["id"] == "BIGINT"


def test_encodings_survive(engine: DataEngine, data_dir: Path) -> None:
    engine.import_file(ImportFileIn(path="data/messy/cp1252_semicolon.csv"), UI)
    notes = {r[0] for r in _rows(engine, "SELECT DISTINCT note[1] FROM cp1252_semicolon")}
    assert notes == {"€"}
    engine.import_file(ImportFileIn(path="data/messy/utf8_bom_pipe.csv"), UI)
    columns = [r[0] for r in _rows(engine, "SELECT column_name FROM (DESCRIBE utf8_bom_pipe)")]
    assert columns == ["sku", "name", "qty", "price"]


def test_name_clash(engine: DataEngine, data_dir: Path) -> None:
    engine.import_file(ImportFileIn(path="data/transactions.parquet"), UI)
    with pytest.raises(StelleError) as err:
        engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)
    assert err.value.code == "source_exists"


def test_missing_and_outside_files(engine: DataEngine, workspace: Workspace) -> None:
    with pytest.raises(StelleError) as err:
        engine.import_file(ImportFileIn(path="data/nope.csv"), UI)
    assert err.value.code == "file_not_found"
    with pytest.raises(StelleError) as err:
        engine.import_file(ImportFileIn(path="/etc/hosts", kind="csv"), UI)
    assert err.value.code == "path_not_allowed"


def test_missing_linked_file_marks_source_unavailable(
    engine: DataEngine, workspace: Workspace, secrets: Secrets
) -> None:
    data = workspace.root / "data"
    data.mkdir()
    (data / "a.csv").write_text("x\n1\n", encoding="utf-8")
    engine.import_file(ImportFileIn(path="data/a.csv", mode="link"), UI)
    engine.close()
    (data / "a.csv").unlink()
    reopened = DataEngine(workspace, workspace.load_settings(), secrets)
    try:
        [source] = reopened.list_sources().sources
        assert source.status == "unavailable"
        assert source.error and "data/a.csv" in source.error
    finally:
        reopened.close()


def test_describe_table(engine: DataEngine, data_dir: Path) -> None:
    engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)
    out = engine.describe_table("transactions", mcp=False)
    assert out.type == "view"
    assert out.row_count == 50_000
    assert [c.name for c in out.columns][:3] == ["txn_id", "ts", "customer_id"]
    assert len(out.sample.rows) == 10
    with pytest.raises(StelleError) as err:
        engine.describe_table("nope", mcp=False)
    assert err.value.code == "source_not_found"


def test_create_table_and_reopen(
    engine: DataEngine, data_dir: Path, workspace: Workspace, secrets: Secrets
) -> None:
    engine.import_file(ImportFileIn(path="data/transactions.parquet"), UI)
    out = engine.create_table(
        "bursts", "SELECT * FROM transactions WHERE planted_pattern = 'burst'", UI
    )
    assert out.row_count == 1000
    assert load_sources(workspace).get("bursts").sql
    engine.close()
    workspace.database.unlink()
    reopened = DataEngine(workspace, workspace.load_settings(), secrets)
    try:
        assert _rows(reopened, "SELECT count(*) FROM bursts")[0][0] == 1000
    finally:
        reopened.close()


def test_create_table_errors_are_recorded(engine: DataEngine) -> None:
    with pytest.raises(StelleError) as err:
        engine.create_table("x", "SELECT * FROM nowhere", UI)
    assert err.value.code == "query_failed"
    _, entries = engine.history.search(status="failed")
    assert entries[0].kind == "create_table"


def test_remove_source(engine: DataEngine, data_dir: Path, workspace: Workspace) -> None:
    engine.import_file(ImportFileIn(path="data/messy/cp1252_semicolon.csv", mode="link"), UI)
    cached = workspace.cache_dir / "sources" / "cp1252_semicolon.csv"
    assert cached.exists()
    out = engine.remove_source("cp1252_semicolon")
    assert "view cp1252_semicolon" in out.removed
    assert not cached.exists()
    assert (data_dir / "messy" / "cp1252_semicolon.csv").exists()
    assert engine.list_sources().sources == []
    with pytest.raises(StelleError) as err:
        engine.remove_source("cp1252_semicolon")
    assert err.value.code == "source_not_found"


def test_query_result_and_paging(engine: DataEngine, data_dir: Path) -> None:
    engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)
    info = _query(engine, "SELECT txn_id FROM transactions ORDER BY txn_id")
    assert info.total_rows == 50_000
    _, rows = engine.page(info.id, 49_990, 100, mcp=False)
    assert [r[0] for r in rows.rows] == list(range(49_991, 50_001))
    ipc = engine.page_ipc(info.id, 100, 5)
    assert isinstance(ipc, bytes)
    _, entries = engine.history.search()
    assert entries[0].status == "done"
    assert entries[0].row_count == 50_000
    assert entries[0].result_id == info.id


def test_query_errors(engine: DataEngine) -> None:
    job = engine.jobs.wait(engine.start_query("SELECT * FROM nowhere", UI).id, 10)
    assert job.status == JobStatus.FAILED
    assert job.error is not None
    assert job.error.code == "query_failed"
    assert "nowhere" in job.error.message
    _, entries = engine.history.search(status="failed")
    assert entries[0].error_code == "query_failed"


def test_cancel_stops_within_a_second(engine: DataEngine) -> None:
    job = engine.start_query(LONG_QUERY, UI)
    deadline = time.monotonic() + 10
    while engine.jobs.get(job.id).status != JobStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.3)
    started = time.monotonic()
    engine.jobs.cancel(job.id)
    done = engine.jobs.wait(job.id, 5)
    assert done.status == JobStatus.CANCELLED
    assert time.monotonic() - started < 1
    _, entries = engine.history.search(status="cancelled")
    assert [e.sql for e in entries] == [LONG_QUERY]


def test_write_waits_for_queries_then_gives_up(engine: DataEngine, data_dir: Path) -> None:
    engine.db.write_timeout = 0.3
    job = engine.start_query(LONG_QUERY, UI)
    while engine.jobs.get(job.id).status != JobStatus.RUNNING:
        time.sleep(0.01)
    time.sleep(0.2)
    try:
        with pytest.raises(StelleError) as err:
            engine.import_file(ImportFileIn(path="data/transactions.parquet"), UI)
        assert err.value.code == "database_busy"
    finally:
        engine.jobs.cancel(job.id)
        engine.jobs.wait(job.id, 5)


def test_export(engine: DataEngine, data_dir: Path, workspace: Workspace) -> None:
    engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)
    info = _query(
        engine, "SELECT txn_id, ts, amount, country FROM transactions ORDER BY txn_id LIMIT 1000"
    )
    for fmt in ("csv", "parquet", "xlsx"):
        out = engine.export_result(ExportResultIn(result_id=info.id, path=f"out/result.{fmt}"))
        assert out.rows == 1000
        assert out.format == fmt
        assert (workspace.root / out.path).stat().st_size == out.bytes
    # Each export reads back with the same rows.
    for fmt in ("csv", "parquet"):
        engine.import_file(ImportFileIn(path=f"out/result.{fmt}", name=f"back_{fmt}"), UI)
        assert _rows(engine, f"SELECT count(*) FROM back_{fmt}")[0][0] == 1000
    engine.import_file(ImportFileIn(path="out/result.xlsx", name="back_xlsx"), UI)
    assert _rows(engine, "SELECT count(*) FROM back_xlsx")[0][0] == 1000

    with pytest.raises(StelleError) as err:
        engine.export_result(ExportResultIn(result_id=info.id, path="out/result.csv"))
    assert err.value.code == "file_exists"
    with pytest.raises(StelleError) as err:
        engine.export_result(ExportResultIn(result_id=info.id, path="out/result.txt"))
    assert err.value.code == "unsupported_file"
    with pytest.raises(StelleError) as err:
        engine.export_result(ExportResultIn(result_id=info.id, path="../result.csv"))
    assert err.value.code == "path_not_allowed"


def test_memory_limit_and_temp_directory_reach_duckdb(
    workspace: Workspace, secrets: Secrets
) -> None:
    settings = workspace.load_settings()
    settings.duckdb.memory_limit = "256MB"
    settings.duckdb.temp_directory = "spill"
    engine = DataEngine(workspace, settings, secrets)
    try:
        rows = _rows(
            engine,
            "SELECT name, value FROM duckdb_settings() "
            "WHERE name IN ('memory_limit', 'temp_directory')",
        )
        values = {str(r[0]): str(r[1]) for r in rows}
        assert values["memory_limit"] in ("256.0 MiB", "244.1 MiB", "256MB")
        assert values["temp_directory"].endswith("spill")
    finally:
        engine.close()
