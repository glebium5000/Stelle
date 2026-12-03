"""Attaching databases, and keeping their passwords out of everything Stelle writes.

SQLite needs DuckDB's sqlite extension; Postgres and MySQL need theirs plus the
containers from docker-compose.test.yml. Each test skips when what it needs
isn't there. The Postgres and MySQL tests are marked `db`.
"""

import socket
import sqlite3
from pathlib import Path

import duckdb
import pytest

from stelle.core.dispatcher import Completed, Dispatcher, Pending
from stelle.core.errors import StelleError
from stelle.core.jobs import JobStatus
from stelle.core.secrets import EnvStore, Secrets
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine, close_all
from stelle.data.models import QueryOut
from tests.core.helpers import SECRET_NAME, SECRET_VALUE
from tests.data.conftest import UI

PG_PASSWORD = "stelle-test-Pg-9f3k"
MYSQL_PASSWORD = "stelle-test-My-2x7q"


def _extension_available(name: str) -> bool:
    try:
        duckdb.connect().execute(f"LOAD {name}")
    except duckdb.Error:
        return False
    return True


def _port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _everything_written(workspace: Workspace) -> str:
    """sources.yaml plus every text and SQLite file under .stelle/."""
    parts = [workspace.sources_file.read_text(encoding="utf-8")]
    for path in workspace.state.rglob("*"):
        if path.is_file() and path.suffix in (".jsonl", ".json", ".sqlite", ".sqlite-wal"):
            parts.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(parts)


def _rows(result: object) -> list[list[object]]:
    assert isinstance(result, Completed)
    out = QueryOut.model_validate(result.output)  # the dispatcher returns redacted JSON
    assert out.page is not None
    return out.page.rows


def test_password_never_written_when_attach_fails(
    dispatcher: Dispatcher, workspace: Workspace
) -> None:
    """The attach fails here either way: without the extension, or with nothing on port 1.

    The password must not reach the error, sources.yaml, the history or the audit log.
    """
    args = {
        "name": "crm",
        "kind": "postgres",
        "host": "127.0.0.1",
        "port": 1,
        "database": "crm",
        "user": "app",
        "password": f"secret:{SECRET_NAME}",
    }
    dispatcher.allowances.grant("network", "ui")
    # Sending a secret to a host the client picked always asks, allowance or not.
    pending = dispatcher.call("data_attach_database", args, "mcp:test")
    assert isinstance(pending, Pending)
    approved = dispatcher.approve(pending.approval_id, "ui")
    assert approved.error is not None
    assert approved.error.code == "attach_failed"
    assert SECRET_VALUE not in approved.error.message
    assert SECRET_VALUE not in _everything_written(workspace)
    assert "crm" not in workspace.sources_file.read_text(encoding="utf-8")


@pytest.mark.skipif(
    not _extension_available("sqlite"),
    reason="DuckDB's sqlite extension isn't installed (it downloads on first use)",
)
def test_sqlite_attach_read_only(
    dispatcher: Dispatcher, workspace: Workspace, secrets: Secrets, engine: DataEngine
) -> None:
    db = workspace.root / "shop.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE orders (id INTEGER, total REAL)")
        con.executemany("INSERT INTO orders VALUES (?, ?)", [(1, 9.5), (2, 20.0)])
    attached = dispatcher.call(
        "data_attach_database", {"name": "shop", "kind": "sqlite", "path": "shop.sqlite"}, "ui"
    )
    assert isinstance(attached, Completed)
    total = dispatcher.call("data_query", {"sql": "SELECT sum(total) FROM shop.main.orders"}, "ui")
    assert _rows(total) == [[29.5]]

    insert = "INSERT INTO shop.main.orders VALUES (3, 1)"
    with pytest.raises(StelleError):
        dispatcher.call("data_query", {"sql": insert}, "ui")
    # With guard 1 off, the read-only attachment still refuses the write.
    job = engine.jobs.wait(engine.start_query(insert, UI, parse_guard=False).id, 10)
    assert job.status == JobStatus.FAILED
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM orders").fetchone() == (2,)

    # Reopening restores the attachment from sources.yaml.
    close_all()
    reopened = DataEngine(workspace, workspace.load_settings(), secrets)
    try:
        sources = {s.name: s for s in reopened.list_sources().sources}
        assert sources["shop"].status == "ok"
        assert sources["shop"].tables[0].row_count == 2
    finally:
        reopened.close()


SERVERS = [
    ("postgres", 5432, PG_PASSWORD, "public"),
    ("mysql", 3306, MYSQL_PASSWORD, "stelle"),
]


@pytest.mark.db
@pytest.mark.parametrize(("kind", "port", "password", "schema"), SERVERS)
def test_server_attach_read_only(
    kind: str, port: int, password: str, schema: str, workspace: Workspace, fixture_dir: Path
) -> None:
    if not _port_open(port):
        pytest.skip(f"nothing on port {port}; start docker-compose.test.yml")
    if not _extension_available(kind):
        pytest.skip(f"DuckDB's {kind} extension isn't installed")

    # Seed the server from the same transactions fixture, writable, outside Stelle.
    dsn = f"host=127.0.0.1 port={port} user=stelle password={password} " + (
        "dbname=stelle" if kind == "postgres" else "database=stelle"
    )
    seed = duckdb.connect()
    seed.execute(f"LOAD {kind}")
    seed.execute(f"ATTACH '{dsn}' AS seed (TYPE {kind})")
    seed.execute("DROP TABLE IF EXISTS seed.transactions")
    seed.execute(
        "CREATE TABLE seed.transactions AS SELECT txn_id, customer_id, amount, country "
        f"FROM '{fixture_dir / 'transactions.parquet'}' LIMIT 5000"
    )
    seed.close()

    secrets = Secrets(EnvStore({f"STELLE_SECRET_{kind.upper()}_PW": password}))
    dispatcher = Dispatcher(workspace, secrets=secrets)
    try:
        dispatcher.allowances.grant("network", "ui")
        attached = dispatcher.call(
            "data_attach_database",
            {
                "name": "remote",
                "kind": kind,
                "host": "127.0.0.1",
                "port": port,
                "database": "stelle",
                "user": "stelle",
                "password": f"secret:{kind}_pw",
            },
            "mcp:test",
        )
        # A network call that sends a secret always waits, whatever the allowance.
        assert isinstance(attached, Pending)
        approved = dispatcher.approve(attached.approval_id, "ui")
        assert approved.error is None, approved.error
        table = f"remote.{schema}.transactions"
        count = dispatcher.call("data_query", {"sql": f"SELECT count(*) FROM {table}"}, "mcp:test")
        assert _rows(count) == [[5000]]

        with pytest.raises(StelleError) as refused:
            dispatcher.call("data_query", {"sql": f"DELETE FROM {table}"}, "mcp:test")
        assert password not in refused.value.message
        with pytest.raises(StelleError) as failed:
            dispatcher.call("data_query", {"sql": f"SELECT nope FROM {table}"}, "mcp:test")
        assert password not in failed.value.message

        written = _everything_written(workspace)
        assert f"secret:{kind}_pw" in written
        assert password not in written
    finally:
        close_all()
