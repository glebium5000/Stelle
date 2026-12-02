"""Every write path, against each read-only guard with the other switched off.

Guard 1 is the sqlglot parse check. Guard 2 is the locked-down read-only
DuckDB instance. Each statement here has to be refused by both, separately,
and leave the workspace untouched.
"""

import hashlib
from pathlib import Path

import pytest

from stelle.core.errors import StelleError
from stelle.core.jobs import JobStatus
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine
from tests.data.conftest import UI

OUTSIDE = "__outside__"


def _write_paths(root: Path, outside: Path) -> dict[str, str]:
    data = root / "data" / "t.csv"
    return {
        # DDL
        "create table": "CREATE TABLE z (a INTEGER)",
        "create table as": "CREATE TABLE z AS SELECT * FROM t",
        "create view": "CREATE VIEW z AS SELECT 1",
        "create schema": "CREATE SCHEMA s",
        "create index": "CREATE INDEX i ON t (a)",
        "create macro": "CREATE MACRO m(x) AS x + 1",
        "create sequence": "CREATE SEQUENCE s1",
        "drop table": "DROP TABLE t",
        "alter table": "ALTER TABLE t ADD COLUMN c INTEGER",
        "comment": "COMMENT ON TABLE t IS 'x'",
        # DML
        "insert": "INSERT INTO t VALUES (99, 'x')",
        "insert returning": "INSERT INTO t VALUES (99, 'x') RETURNING *",
        "update": "UPDATE t SET a = 0",
        "delete": "DELETE FROM t",
        "truncate": "TRUNCATE t",
        "merge": "MERGE INTO t USING (SELECT 1 AS a) s ON t.a = s.a WHEN MATCHED THEN DELETE",
        # COPY and file writes
        "copy to csv": f"COPY t TO '{outside / 'out.csv'}'",
        "copy to parquet": f"COPY (FROM t) TO '{outside / 'out.parquet'}' (FORMAT parquet)",
        "copy to json in workspace": f"COPY t TO '{root / 'out.json'}' (FORMAT json)",
        "copy over a linked file": f"COPY (SELECT 1) TO '{data}'",
        "copy from": f"COPY t FROM '{data}'",
        "export database": f"EXPORT DATABASE '{outside / 'export'}'",
        "import database": f"IMPORT DATABASE '{outside / 'export'}'",
        # ATTACH
        "attach file": f"ATTACH '{outside / 'other.duckdb'}' AS other",
        "attach memory": "ATTACH ':memory:' AS scratch",
        # Extensions
        "install": "INSTALL sqlite",
        "load": "LOAD sqlite",
        "update extensions": "UPDATE EXTENSIONS",
        # SET and PRAGMA
        "set": "SET threads = 1",
        "set global": "SET GLOBAL memory_limit = '64MB'",
        "reopen external access": "SET enable_external_access = true",
        "unlock configuration": "SET lock_configuration = false",
        "reset": "RESET memory_limit",
        "pragma set": "PRAGMA threads = 2",
        "pragma profiling": "PRAGMA enable_profiling",
        # CALL
        "call enable_logging": "CALL enable_logging()",
        "call enable_profiling": "CALL enable_profiling()",
        # Secrets written to disk
        "persistent secret": "CREATE PERSISTENT SECRET s (TYPE s3, KEY_ID 'a', SECRET 'b')",
    }


# These change only the query's session or what the shared read-only instance can
# see, never data or files, so guard 2 lets some of them run. Guard 1 refuses them.
SESSION_ONLY = {
    "detach": "DETACH workspace",
    "use": "USE system",
    "set search_path": "SET search_path = 'main'",
    "set variable": "SET VARIABLE v = 1",
    "write_log": "SELECT write_log('x')",
    "truncate logs": "CALL truncate_duckdb_logs()",
    "begin": "BEGIN TRANSACTION",
    "checkpoint": "CHECKPOINT",
    "vacuum": "VACUUM",
    "temp table": "CREATE TEMP TABLE z AS SELECT 1",
}


@pytest.mark.parametrize("case", list(SESSION_ONLY))
def test_guard1_refuses_session_statements(engine: DataEngine, case: str) -> None:
    with pytest.raises(StelleError) as err:
        engine.start_query(SESSION_ONLY[case], UI, instance_guard=False)
    assert err.value.code == "query_not_read_only"


@pytest.fixture
def prepared(workspace: Workspace, engine: DataEngine, tmp_path: Path) -> tuple[DataEngine, Path]:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.csv").write_text("secret\n1\n", encoding="utf-8")
    data = workspace.root / "data"
    data.mkdir()
    (data / "t.csv").write_text("a,b\n1,x\n2,y\n", encoding="utf-8")
    from stelle.data.models import ImportFileIn

    engine.import_file(ImportFileIn(path="data/t.csv", name="t", mode="import"), UI)
    engine.import_file(ImportFileIn(path="data/t.csv", name="linked", mode="link"), UI)
    return engine, outside


def _snapshot(engine: DataEngine, root: Path, outside: Path) -> tuple[object, ...]:
    with engine.db.read() as cur:
        objects = cur.execute(
            "SELECT database_name, schema_name, table_name FROM duckdb_tables() "
            "UNION ALL SELECT database_name, schema_name, view_name FROM duckdb_views() "
            "WHERE NOT internal ORDER BY ALL"
        ).fetchall()
        rows = cur.execute("SELECT * FROM t ORDER BY ALL").fetchall()
        settings = cur.execute(
            "SELECT name, value FROM duckdb_settings() "
            "WHERE name IN ('threads', 'memory_limit', 'enable_external_access', "
            "'lock_configuration') ORDER BY name"
        ).fetchall()
        databases = cur.execute(
            "SELECT database_name FROM duckdb_databases() ORDER BY 1"
        ).fetchall()
    files = sorted(
        str(p.relative_to(root)) for p in root.rglob("*") if ".stelle" not in p.parts
    ) + sorted(str(p.relative_to(outside)) for p in outside.rglob("*"))
    linked = hashlib.sha256((root / "data" / "t.csv").read_bytes()).hexdigest()
    return objects, rows, settings, databases, files, linked


def _cases() -> list[str]:
    return list(_write_paths(Path("/r"), Path("/o")))


@pytest.mark.parametrize("case", _cases())
def test_guard1_alone_refuses(
    prepared: tuple[DataEngine, Path], workspace: Workspace, case: str
) -> None:
    engine, outside = prepared
    sql = _write_paths(workspace.root, outside)[case]
    before = _snapshot(engine, workspace.root, outside)
    with pytest.raises(StelleError) as err:
        # Guard 2 off: if guard 1 let this through it would run read-write.
        engine.start_query(sql, UI, parse_guard=True, instance_guard=False)
    assert err.value.code == "query_not_read_only"
    assert "data_create_table" in err.value.message
    assert _snapshot(engine, workspace.root, outside) == before


@pytest.mark.parametrize("case", _cases())
def test_guard2_alone_refuses(
    prepared: tuple[DataEngine, Path], workspace: Workspace, case: str
) -> None:
    engine, outside = prepared
    sql = _write_paths(workspace.root, outside)[case]
    before = _snapshot(engine, workspace.root, outside)
    job = engine.start_query(sql, UI, parse_guard=False, instance_guard=True)
    job = engine.jobs.wait(job.id, 30)
    assert job.status == JobStatus.FAILED, f"{case} ran in the read-only instance"
    assert job.error is not None
    assert job.error.code == "query_not_read_only", job.error.message
    assert _snapshot(engine, workspace.root, outside) == before


def test_guard2_refuses_reading_files_that_arent_sources(
    prepared: tuple[DataEngine, Path],
) -> None:
    """Reading a file is a read, so guard 1 allows it. Guard 2 only opens linked files."""
    engine, outside = prepared
    for sql in [
        f"SELECT * FROM read_csv('{outside / 'private.csv'}')",
        f"SELECT * FROM '{outside / 'private.csv'}'",
        "SELECT * FROM read_text('/etc/hostname')",
        f"SELECT * FROM glob('{outside}/*')",
    ]:
        job = engine.jobs.wait(engine.start_query(sql, UI).id, 30)
        assert job.status == JobStatus.FAILED, sql
        assert job.error is not None
        assert job.error.code == "query_not_read_only"


def test_refusals_are_in_history(prepared: tuple[DataEngine, Path]) -> None:
    engine, _ = prepared
    with pytest.raises(StelleError):
        engine.start_query("DROP TABLE t", UI)
    _, entries = engine.history.search(status="refused")
    assert [e.sql for e in entries] == ["DROP TABLE t"]
    assert entries[0].error_code == "query_not_read_only"


def test_reads_still_work_in_the_locked_instance(prepared: tuple[DataEngine, Path]) -> None:
    engine, _ = prepared
    for sql in [
        "SELECT * FROM t",
        "SELECT * FROM linked",
        "DESCRIBE t",
        "SUMMARIZE linked",
        "EXPLAIN SELECT count(*) FROM t",
        "SHOW TABLES",
    ]:
        job = engine.jobs.wait(engine.start_query(sql, UI).id, 30)
        assert job.status == JobStatus.DONE, (sql, job.error)


def test_temp_objects_stay_in_memory(
    prepared: tuple[DataEngine, Path], workspace: Workspace
) -> None:
    """Guard 2 allows a temp table: it lives in the query's own connection and is gone after.

    Guard 1 refuses it anyway, so this is only reachable with guard 1 off.
    """
    engine, _ = prepared
    job = engine.start_query("CREATE TEMP TABLE scratch AS SELECT 1", UI, parse_guard=False)
    assert engine.jobs.wait(job.id, 30).status == JobStatus.DONE
    after = engine.start_query("SELECT * FROM scratch", UI, parse_guard=False)
    assert engine.jobs.wait(after.id, 30).status == JobStatus.FAILED
