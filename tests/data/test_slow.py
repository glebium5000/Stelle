"""Large-data checks. Marked `slow`: run them with `uv run pytest -m slow`. Never in CI."""

import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pyarrow as pa
import pytest
from fixtures import transactions

from stelle.core.jobs import JobStatus
from stelle.core.secrets import Secrets
from stelle.core.workspace import Workspace
from stelle.data.engine import DataEngine
from stelle.data.models import ImportFileIn
from stelle.data.results import ResultInfo
from tests.data.conftest import UI

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def big_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("big") / "transactions.parquet"
    return transactions.generate(path, rows=transactions.FULL_ROWS)


def _done(engine: DataEngine, sql: str) -> ResultInfo:
    job = engine.jobs.wait(engine.start_query(sql, UI).id, 600)
    assert job.status == JobStatus.DONE, job.error
    assert isinstance(job.result, ResultInfo)
    return job.result


def test_five_million_rows_in_512_mb(
    workspace: Workspace, secrets: Secrets, big_file: Path
) -> None:
    settings = workspace.load_settings()
    settings.duckdb.memory_limit = "512MB"
    data = workspace.root / "data"
    data.mkdir()
    shutil.copyfile(big_file, data / "transactions.parquet")
    engine = DataEngine(workspace, settings, secrets)
    try:
        engine.import_file(ImportFileIn(path="data/transactions.parquet", mode="link"), UI)

        grouped = _done(
            engine,
            "SELECT customer_id, device_id, count(*) AS n, sum(amount) AS total, "
            "list(txn_id ORDER BY ts) AS txns FROM transactions GROUP BY ALL",
        )
        assert grouped.total_rows > 250_000

        full = _done(engine, "SELECT * FROM transactions ORDER BY txn_id")
        assert full.total_rows == transactions.FULL_ROWS

        rng = random.Random(1)
        for offset in [0, 1, 65_535, 65_536, 4_999_990, *rng.sample(range(5_000_000), 20)]:
            before = pa.total_allocated_bytes()
            table = engine.results.page(full.id, offset, 500)
            grew = pa.total_allocated_bytes() - before
            expected = list(range(offset + 1, min(offset + 501, transactions.FULL_ROWS + 1)))
            assert table.column("txn_id").to_pylist() == expected
            # One page, not the whole 5-million-row result.
            assert grew < 50 * 1024 * 1024
            del table
    finally:
        engine.close()


BIG_ROWS = 75_000_000
"""About 4.3 GiB of uncompressed Parquet."""


def _write_big_parquet(path: Path) -> None:
    """In a separate process, so writing it doesn't count towards the test's peak memory.

    Uncompressed, with an md5 string per row, so the file stays over 4 GB on disk.
    """
    script = (
        "import duckdb, sys\n"
        "con = duckdb.connect()\n"
        "con.execute(\"SET memory_limit = '2GB'\")\n"
        'con.execute(f"""COPY (SELECT range AS id, range % 5000000 AS customer, '
        "(range * 7919) % 1000 AS shop, random() * 500 AS amount, "
        "md5(range::VARCHAR) AS ref FROM range({int(sys.argv[2])})) "
        'TO \'{sys.argv[1]}\' (FORMAT parquet, COMPRESSION uncompressed)""")\n'
    )
    subprocess.run([sys.executable, "-c", script, str(path), str(BIG_ROWS)], check=True)


@pytest.mark.skipif(sys.platform == "win32", reason="Peak memory is read with getrusage")
def test_group_by_over_a_4_gb_parquet_file_in_2_gb(
    workspace: Workspace, secrets: Secrets, tmp_path: Path
) -> None:
    """The brief's check: a group-by over Parquet bigger than 4 GB with memory_limit 2GB.

    Prints the time and this process's peak resident memory for the release checklist.
    """
    data = workspace.root / "data"
    data.mkdir()
    path = data / "big.parquet"
    _write_big_parquet(path)
    size = path.stat().st_size
    assert size > 4 * 1024**3, size

    settings = workspace.load_settings()
    settings.duckdb.memory_limit = "2GB"
    engine = DataEngine(workspace, settings, secrets)
    try:
        engine.import_file(ImportFileIn(path="data/big.parquet", mode="link"), UI)
        started = time.monotonic()
        grouped = _done(
            engine,
            "SELECT customer, count(*) AS n, sum(amount) AS total, count(DISTINCT shop) AS shops "
            "FROM big GROUP BY customer",
        )
        elapsed = time.monotonic() - started
    finally:
        engine.close()
    assert grouped.total_rows == 5_000_000

    import resource  # not on Windows

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_bytes = peak if sys.platform == "darwin" else peak * 1024
    print(
        f"\n4 GB group-by: file {size / 1024**3:.2f} GiB, {BIG_ROWS:,} rows, "
        f"{elapsed:.1f} s, peak RSS {peak_bytes / 1024**3:.2f} GiB"
    )
    # DuckDB's limit covers its buffers; the process also holds Python, Arrow and the result.
    assert peak_bytes < 3 * 1024**3
